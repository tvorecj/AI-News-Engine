import json
import http.client
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from html.parser import HTMLParser


MAX_REQUESTS = 8
MAX_ARTICLE_PAGES = 4
MAX_RESPONSE_BYTES = 1_000_000
TIMEOUT_SECONDS = 12

ARTICLE_TYPES = {"article", "newsarticle", "blogposting", "techarticle"}
NEWS_TERMS = (
    "news", "blog", "press", "research", "article",
    "announcement", "update", "media", "insight",
)


class MetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.links = []
        self.language = None
        self.jsonld = []
        self.title = []
        self._in_title = False
        self._script_type = ""
        self._script_parts = []

    def handle_starttag(self, tag, attrs):
        attributes = {str(key).casefold(): value or "" for key, value in attrs}
        tag = str(tag).casefold()
        if tag == "html":
            self.language = attributes.get("lang") or attributes.get("xml:lang")
        elif tag == "meta":
            key = (
                attributes.get("property")
                or attributes.get("name")
                or attributes.get("itemprop")
                or ""
            ).casefold()
            value = attributes.get("content", "").strip()
            if key and value:
                self.meta[key] = value
        elif tag == "link":
            href = attributes.get("href", "").strip()
            rel = set(attributes.get("rel", "").casefold().split())
            if href and "canonical" in rel:
                self.meta["canonical"] = href
        elif tag == "a":
            href = attributes.get("href", "").strip()
            label = attributes.get("aria-label", "").strip()
            if href:
                self.links.append((href, label))
        elif tag == "title":
            self._in_title = True
        elif tag == "script":
            self._script_type = attributes.get("type", "").casefold()
            self._script_parts = []

    def handle_endtag(self, tag):
        tag = str(tag).casefold()
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            if "ld+json" in self._script_type and self._script_parts:
                self.jsonld.append("".join(self._script_parts))
            self._script_type = ""
            self._script_parts = []

    def handle_data(self, data):
        if self._in_title:
            self.title.append(data)
        if self._script_type:
            self._script_parts.append(data)


def _safe_url(url, base_url):
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        candidate = urllib.parse.urlsplit(
            urllib.parse.urljoin(base_url, url.strip())
        )
        base = urllib.parse.urlsplit(base_url)
        hostname = candidate.hostname
        base_hostname = base.hostname
    except (AttributeError, ValueError):
        return None
    if candidate.scheme.casefold() not in {"http", "https"}:
        return None
    if not hostname or candidate.username or candidate.password:
        return None
    if not base_hostname:
        return None
    hostname = hostname.casefold().rstrip(".")
    base_hostname = base_hostname.casefold().rstrip(".")
    if hostname != base_hostname and not hostname.endswith("." + base_hostname):
        return None
    return candidate.geturl()


def _walk_jsonld(value):
    if isinstance(value, list):
        for item in value:
            yield from _walk_jsonld(item)
    elif isinstance(value, dict):
        yield value
        for key in ("@graph", "mainEntity", "mainEntityOfPage", "hasPart"):
            if key in value:
                yield from _walk_jsonld(value[key])


def _schema_types(value):
    types = value.get("@type", [])
    if isinstance(types, str):
        types = [types]
    if not isinstance(types, list):
        return set()
    return {
        str(item).rsplit("/", 1)[-1].casefold()
        for item in types
        if isinstance(item, str)
    }


def _schema_url(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("@id") or value.get("url")
    return None


def extract_html_items(body, page_url, include_invalid=False):
    parser = MetadataParser()
    parser.feed(body.decode("utf-8", errors="replace"))
    page_title = " ".join(" ".join(parser.title).split())
    language = parser.language or parser.meta.get("og:locale")
    canonical = _safe_url(parser.meta.get("canonical", page_url), page_url) or page_url
    items = []
    seen_urls = set()

    for raw in parser.jsonld:
        try:
            document = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for obj in _walk_jsonld(document):
            if not _schema_types(obj).intersection(ARTICLE_TYPES):
                continue
            title = obj.get("headline") or obj.get("name")
            published = (
                obj.get("datePublished")
                or obj.get("dateCreated")
                or obj.get("dateModified")
            )
            url_value = _schema_url(obj.get("url")) or _schema_url(
                obj.get("mainEntityOfPage")
            )
            link = _safe_url(url_value or canonical, page_url)
            if (
                not isinstance(title, str) or not title.strip()
                or not isinstance(published, str) or not published.strip()
                or not link
            ):
                if include_invalid:
                    description = obj.get("description")
                    if not isinstance(description, str):
                        description = parser.meta.get("og:description") or ""
                    items.append({
                        "title": title,
                        "link": link or url_value,
                        "published": published,
                        "description": description,
                        "_diagnostic_invalid_url": bool(url_value and not link),
                    })
                continue
            if link in seen_urls:
                continue
            description = obj.get("description")
            if not isinstance(description, str):
                description = parser.meta.get("og:description") or ""
            items.append({
                "title": title.strip(),
                "link": link,
                "published": published.strip(),
                "description": description.strip(),
            })
            seen_urls.add(link)

    og_type = parser.meta.get("og:type", "").casefold()
    published = next(
        (
            parser.meta[key]
            for key in (
                "article:published_time",
                "date",
                "datepublished",
                "pubdate",
                "publishdate",
            )
            if isinstance(parser.meta.get(key), str)
            and parser.meta.get(key).strip()
        ),
        None,
    )
    headline = parser.meta.get("og:title") or page_title
    if (og_type == "article" or published) and headline and published:
        link = _safe_url(canonical, page_url)
        if link and link not in seen_urls:
            description = (
                parser.meta.get("og:description")
                or parser.meta.get("description")
                or ""
            )
            items.append({
                "title": headline.strip(),
                "link": link,
                "published": published.strip(),
                "description": description,
            })

    return items, parser.links, language


def _fetch_url(url, timeout, max_bytes):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "AI-News-Engine/1.0",
            "Accept": "text/html, application/xhtml+xml, application/xml",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("response exceeded size limit")
        content_type = response.headers.get("Content-Type")
        return {
            "status": response.status,
            "final_url": response.geturl(),
            "content_type": content_type if isinstance(content_type, str) else "",
            "body": body,
        }


def _is_html(response):
    content_type = response.get("content_type")
    if not content_type:
        return True
    return content_type.casefold().startswith(
        ("text/html", "application/xhtml+xml")
    )


def _sitemap_urls(body, base_url):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    urls = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1].casefold() != "loc":
            continue
        if element.text and element.text.strip():
            urls.append(_safe_url(element.text.strip(), base_url))
    return [url for url in urls if url]


def _news_link_score(url, label=""):
    value = f"{urllib.parse.urlsplit(url).path} {label}".casefold()
    return sum(term in value for term in NEWS_TERMS)


def fetch_html_source(source_name, site_url, timeout=TIMEOUT_SECONDS,
                      max_bytes=MAX_RESPONSE_BYTES, include_invalid=False):
    del source_name
    try:
        robots_url = urllib.parse.urljoin(site_url, "/robots.txt")
        robots = urllib.robotparser.RobotFileParser(robots_url)
        try:
            robots_response = _fetch_url(robots_url, timeout, max_bytes)
            robots.parse(
                robots_response["body"].decode(
                    "utf-8", errors="replace"
                ).splitlines()
            )
        except urllib.error.HTTPError as error:
            if error.code not in {404, 410}:
                raise
            robots.parse([])

        if not robots.can_fetch("AI-News-Engine/1.0", site_url):
            raise ValueError("robots.txt disallows official homepage")

        homepage = _fetch_url(site_url, timeout, max_bytes)
        if homepage["status"] != 200:
            raise ValueError(
                f"unexpected HTTP status {homepage['status']}"
            )
        if not _is_html(homepage):
            raise ValueError("official homepage is not HTML")

        homepage_url = homepage["final_url"]
        if _safe_url(homepage_url, site_url) is None:
            raise ValueError("official homepage redirected outside approved domain")

        _, links, _ = extract_html_items(
            homepage["body"], homepage_url, include_invalid=include_invalid
        )
        targets = []
        for href, label in links:
            absolute = _safe_url(href, homepage_url)
            if absolute and _news_link_score(absolute, label):
                targets.append(absolute)

        sitemap_url = urllib.parse.urljoin(homepage_url, "/sitemap.xml")
        if robots.can_fetch("AI-News-Engine/1.0", sitemap_url):
            try:
                sitemap = _fetch_url(sitemap_url, timeout, max_bytes)
                if sitemap["status"] == 200:
                    targets.extend(
                        url for url in _sitemap_urls(
                            sitemap["body"], sitemap["final_url"]
                        )
                        if _news_link_score(url)
                    )
            except (urllib.error.URLError, urllib.error.HTTPError,
                    http.client.HTTPException, OSError, ValueError):
                pass

        targets = list(dict.fromkeys(targets))
        targets.sort(key=lambda url: _news_link_score(url), reverse=True)
        items = []
        seen = set()
        requests = 1
        for target in targets[:MAX_ARTICLE_PAGES]:
            if requests >= MAX_REQUESTS:
                break
            if not robots.can_fetch("AI-News-Engine/1.0", target):
                continue
            try:
                response = _fetch_url(target, timeout, max_bytes)
                requests += 1
                if response["status"] != 200 or not _is_html(response):
                    continue
                final_url = response["final_url"]
                if _safe_url(final_url, homepage_url) is None:
                    continue
                article_items, _, _ = extract_html_items(
                    response["body"], final_url, include_invalid=include_invalid
                )
                for item in article_items:
                    item_link = item["link"]
                    if item_link is None and include_invalid:
                        items.append(item)
                    elif include_invalid or item_link not in seen:
                        items.append(item)
                        if item_link:
                            seen.add(item_link)
            except (
                urllib.error.URLError,
                urllib.error.HTTPError,
                OSError,
                ValueError,
            ):
                continue
        return items, None
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        OSError,
        ValueError,
    ) as error:
        return None, f"{type(error).__name__}: {error}"
