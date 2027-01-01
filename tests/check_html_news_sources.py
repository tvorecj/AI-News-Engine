#!/usr/bin/env python3
"""Batch-check public HTML news pages for Chinese AI and robotics candidates."""

import argparse
import concurrent.futures
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

import check_news_sources


CHINESE_CANDIDATES = check_news_sources.CHINESE_CANDIDATES
DEFAULT_REPORT = TESTS_DIR / "check_html_news_report.json"
MAX_WORKERS = 6
DEFAULT_TIMEOUT = 12
DEFAULT_MAX_BYTES = 1_000_000
MAX_REQUESTS_PER_CANDIDATE = 8
MAX_ARTICLE_PAGES = 4
PRIORITY_CANDIDATES = {
    "DeepSeek",
    "Moonshot AI / Kimi",
    "MiniMax",
    "ByteDance / Doubao / Seed",
    "Unitree Robotics",
    "AgiBot",
}
ARTICLE_TYPES = {"article", "newsarticle", "blogposting", "techarticle"}
NEWS_PATH_TERMS = (
    "news", "blog", "press", "research", "article", "announcement",
    "update", "media", "insight",
)
DATE_KEYS = {
    "article:published_time",
    "date",
    "datepublished",
    "date_published",
    "datecreated",
    "date_created",
    "pubdate",
    "publishdate",
    "published_time",
    "dc.date",
    "dc.date.issued",
    "parsely-pub-date",
}


class PageMetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.links = []
        self.language = None
        self.page_title = []
        self.jsonld = []
        self._in_title = False
        self._script_type = ""
        self._script_parts = []

    def handle_starttag(self, tag, attrs):
        attributes = {key.casefold(): value or "" for key, value in attrs}
        tag = tag.casefold()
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
            if href:
                rel = set(attributes.get("rel", "").casefold().split())
                if "canonical" in rel:
                    self.meta["canonical"] = href
                elif "alternate" in rel:
                    self.meta["alternate"] = href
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
        tag = tag.casefold()
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            if "ld+json" in self._script_type and self._script_parts:
                self.jsonld.append("".join(self._script_parts))
            self._script_type = ""
            self._script_parts = []

    def handle_data(self, data):
        if self._in_title:
            self.page_title.append(data)
        if self._script_type:
            self._script_parts.append(data)


def _safe_url(url, base_url):
    try:
        candidate = urllib.parse.urlsplit(urllib.parse.urljoin(base_url, url.strip()))
        base = urllib.parse.urlsplit(base_url)
    except (AttributeError, ValueError):
        return None
    if candidate.scheme.casefold() not in {"http", "https"} or not candidate.hostname:
        return None
    if candidate.username is not None or candidate.password is not None:
        return None
    host = candidate.hostname.casefold().rstrip(".")
    base_host = (base.hostname or "").casefold().rstrip(".")
    if host != base_host and not host.endswith("." + base_host):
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


def _schema_types(obj):
    value = obj.get("@type", [])
    if isinstance(value, str):
        value = [value]
    return {
        str(item).rsplit("/", 1)[-1].casefold()
        for item in value
        if isinstance(item, str)
    }


def _schema_url(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("@id") or value.get("url")
    return None


def extract_articles(body, page_url):
    parser = PageMetadataParser()
    parser.feed(body.decode("utf-8", errors="replace"))
    meta = parser.meta
    page_title = " ".join(" ".join(parser.page_title).split())
    page_language = parser.language or meta.get("og:locale")
    canonical = _safe_url(meta.get("canonical", page_url), page_url) or page_url

    articles = []
    seen = set()
    for raw in parser.jsonld:
        try:
            document = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for obj in _walk_jsonld(document):
            if not _schema_types(obj).intersection(ARTICLE_TYPES):
                continue
            headline = obj.get("headline") or obj.get("name") or meta.get("og:title") or page_title
            date = (
                obj.get("datePublished")
                or obj.get("dateCreated")
                or obj.get("dateModified")
                or _meta_date(meta)
            )
            description = obj.get("description") or meta.get("og:description") or meta.get("description")
            link = _schema_url(obj.get("url")) or _schema_url(
                obj.get("mainEntityOfPage")
            ) or canonical
            article = _article_record(headline, date, link, description, page_language, page_url)
            if article and article["url"] not in seen:
                articles.append(article)
                seen.add(article["url"])

    og_type = meta.get("og:type", "").casefold()
    date = _meta_date(meta)
    headline = meta.get("og:title") or page_title
    if (og_type == "article" or date) and headline:
        article = _article_record(
            headline,
            date,
            canonical,
            meta.get("og:description") or meta.get("description"),
            page_language,
            page_url,
        )
        if article and article["url"] not in seen:
            articles.append(article)

    return articles, parser.links, page_language, canonical


def _meta_date(meta):
    for key in DATE_KEYS:
        if meta.get(key):
            return meta[key]
    return None


def _article_record(title, date, url, description, language, page_url):
    if isinstance(title, dict):
        title = title.get("name")
    if isinstance(date, dict):
        date = date.get("@value")
    if not isinstance(title, str) or not title.strip():
        return None
    if not isinstance(date, str) or not date.strip():
        return None
    if not isinstance(url, str) or not url.strip():
        return None
    article_url = _safe_url(url, page_url)
    if article_url is None:
        return None
    if not isinstance(description, str):
        description = ""
    return {
        "title": title.strip(),
        "date_published": date.strip(),
        "url": article_url,
        "description": description.strip(),
        "language": language or "unknown",
        "source_page": page_url,
    }


def _sitemap_urls(body, base_url):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    return [
        urllib.parse.urljoin(base_url, element.text.strip())
        for element in root.iter()
        if element.tag.rsplit("}", 1)[-1].casefold() == "loc"
        and element.text
        and element.text.strip()
    ]


def _news_link_score(url, label=""):
    value = f"{urllib.parse.urlsplit(url).path} {label}".casefold()
    return sum(term in value for term in NEWS_PATH_TERMS)


def _error_kind(error):
    if isinstance(error, urllib.error.HTTPError):
        return "http_error"
    if isinstance(error, urllib.error.URLError):
        reason = getattr(error, "reason", error)
        text = str(reason).casefold()
        if "ssl" in text or "tls" in text or "certificate" in text:
            return "ssl_error"
        if isinstance(reason, OSError) or "dns" in text or "resolve" in text or "name" in text:
            return "dns_error"
        return "network_error"
    if isinstance(error, (TimeoutError, ConnectionError)):
        return "network_error"
    return "parse_error"


def fetch_url(url, timeout, max_bytes):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "AI-News-Engine-HTML-Audit/1.0",
            "Accept": "text/html, application/xml, text/xml;q=0.9",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("response exceeded size limit")
        return {
            "http_status": response.status,
            "final_url": response.geturl(),
            "content_type": response.headers.get("Content-Type", ""),
            "body": body,
        }


def inspect_candidate(name, site_url, timeout, max_bytes):
    result = {
        "company": name,
        "official_site": site_url,
        "priority": "high" if name in PRIORITY_CANDIDATES else "normal",
        "site_http_status": None,
        "final_url": None,
        "language": "unknown",
        "news_pages_checked": 0,
        "articles": [],
        "sitemaps_checked": [],
        "status": "manual_check",
        "error": None,
        "requests_made": 0,
        "limitations": [],
    }
    try:
        result["requests_made"] += 1
        robots_url = urllib.parse.urljoin(site_url, "/robots.txt")
        robots = urllib.robotparser.RobotFileParser(robots_url)
        try:
            robots_response = fetch_url(robots_url, timeout, max_bytes)
            robots.parse(robots_response["body"].decode("utf-8", errors="replace").splitlines())
        except urllib.error.HTTPError as error:
            if error.code not in {404, 410}:
                result.update(
                    status="robots_unavailable",
                    error=f"HTTPError: robots.txt returned {error.code}",
                )
                return result
            robots.parse([])

        if not robots.can_fetch("AI-News-Engine-HTML-Audit", site_url):
            result.update(
                status="robots_disallowed",
                limitations=["robots.txt disallows checking the homepage"],
            )
            return result

        site = fetch_url(site_url, timeout, max_bytes)
        result["requests_made"] += 1
        result["site_http_status"] = site["http_status"]
        result["final_url"] = site["final_url"]
        content_type = site.get("content_type")
        if content_type and (
            not isinstance(content_type, str)
            or not content_type.casefold().startswith(
                ("text/html", "application/xhtml+xml")
            )
        ):
            result.update(status="non_html_site", limitations=["Homepage is not HTML"])
            return result

        homepage_articles, links, language, canonical = extract_articles(
            site["body"], site["final_url"]
        )
        result["language"] = language or "unknown"
        result["articles"].extend(homepage_articles)

        homepage = urllib.parse.urlsplit(site["final_url"])
        sitemap_targets = [urllib.parse.urljoin(site["final_url"], "/sitemap.xml")]
        for href, _ in links:
            absolute = _safe_url(href, site["final_url"])
            if absolute and "sitemap" in absolute.casefold():
                sitemap_targets.append(absolute)
        sitemap_urls = []
        for sitemap_url in dict.fromkeys(sitemap_targets):
            if result["requests_made"] >= MAX_REQUESTS_PER_CANDIDATE:
                break
            if not robots.can_fetch("AI-News-Engine-HTML-Audit", sitemap_url):
                result["limitations"].append("robots.txt disallows a sitemap")
                continue
            result["requests_made"] += 1
            try:
                sitemap = fetch_url(sitemap_url, timeout, max_bytes)
                result["sitemaps_checked"].append(sitemap["final_url"])
                sitemap_urls.extend(_sitemap_urls(sitemap["body"], sitemap["final_url"]))
            except urllib.error.HTTPError as error:
                if error.code not in {404, 410}:
                    result["limitations"].append(f"Sitemap HTTP {error.code}")
            except Exception as error:
                result["limitations"].append(f"Sitemap check: {type(error).__name__}")

        page_targets = []
        for href, label in links:
            absolute = _safe_url(href, site["final_url"])
            if absolute and _news_link_score(absolute, label):
                page_targets.append(absolute)
        for candidate_url in sitemap_urls:
            absolute = _safe_url(candidate_url, site["final_url"])
            if absolute and _news_link_score(absolute):
                page_targets.append(absolute)
        page_targets = list(dict.fromkeys(page_targets))
        page_targets.sort(key=lambda url: _news_link_score(url), reverse=True)

        for page_url in page_targets[:MAX_ARTICLE_PAGES]:
            if result["requests_made"] >= MAX_REQUESTS_PER_CANDIDATE:
                break
            if not robots.can_fetch("AI-News-Engine-HTML-Audit", page_url):
                result["limitations"].append("robots.txt disallows a discovered news page")
                continue
            result["requests_made"] += 1
            try:
                page = fetch_url(page_url, timeout, max_bytes)
                content_type = page.get("content_type")
                if content_type and (
                    not isinstance(content_type, str)
                    or not content_type.casefold().startswith(
                        ("text/html", "application/xhtml+xml")
                    )
                ):
                    continue
                articles, _, page_language, _ = extract_articles(
                    page["body"], page["final_url"]
                )
                result["news_pages_checked"] += 1
                if page_language and result["language"] == "unknown":
                    result["language"] = page_language
                result["articles"].extend(articles)
            except urllib.error.HTTPError as error:
                result["limitations"].append(f"News page HTTP {error.code}")
            except Exception as error:
                result["limitations"].append(f"News page check: {type(error).__name__}")

        unique_articles = {}
        for article in result["articles"]:
            unique_articles.setdefault(article["url"], article)
        result["articles"] = list(unique_articles.values())
        if result["articles"]:
            result["status"] = "articles_found"
        elif page_targets:
            result["status"] = "pages_checked_no_article_metadata"
            result["limitations"].append(
                "No dated Article/NewsArticle metadata was confirmed on sampled pages"
            )
        else:
            result["status"] = "no_news_pages_discovered"
            result["limitations"].append(
                "No same-site news links were found in homepage HTML or sitemap"
            )
        return result
    except Exception as error:
        result["status"] = _error_kind(error)
        result["error"] = f"{type(error).__name__}: {error}"
        if isinstance(error, urllib.error.HTTPError):
            result["site_http_status"] = error.code
            result["final_url"] = error.geturl()
        return result


def build_report(timeout=DEFAULT_TIMEOUT, max_bytes=DEFAULT_MAX_BYTES, workers=MAX_WORKERS):
    worker_count = min(MAX_WORKERS, workers, len(CHINESE_CANDIDATES) or 1)
    candidates = sorted(
        CHINESE_CANDIDATES.items(),
        key=lambda item: (
            item[0] not in PRIORITY_CANDIDATES,
            item[0].casefold(),
        ),
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [
            executor.submit(
                inspect_candidate, name, url, timeout, max_bytes
            )
            for name, url in candidates
        ]
        results = [future.result() for future in futures]
    results.sort(key=lambda result: (result["priority"] != "high", result["company"]))
    summary = {}
    for result in results:
        summary[result["status"]] = summary.get(result["status"], 0) + 1
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candidate_count": len(results),
        "workers": worker_count,
        "timeout_seconds": timeout,
        "max_response_bytes": max_bytes,
        "max_requests_per_candidate": MAX_REQUESTS_PER_CANDIDATE,
        "summary": summary,
        "results": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect official HTML news pages for Chinese AI candidates."
    )
    parser.add_argument("--output", default=str(DEFAULT_REPORT))
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    args = parser.parse_args(argv)
    if min(args.timeout, args.max_bytes, args.workers) < 1:
        parser.error("--timeout, --max-bytes and --workers must be positive")

    report = build_report(
        timeout=args.timeout,
        max_bytes=args.max_bytes,
        workers=min(args.workers, MAX_WORKERS),
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Перевірено кандидатів: {report['candidate_count']}; "
        f"потоків: {report['workers']}; підсумок: {report['summary']}"
    )
    print(f"Звіт: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
