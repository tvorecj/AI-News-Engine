import concurrent.futures
import http.client
import html
import json
import news_archive
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import html_news_sources


SOURCES = {
    "Microsoft": "https://blogs.microsoft.com/feed/",
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google AI": "https://blog.google/innovation-and-ai/technology/ai/rss/",
    "NVIDIA": "https://blogs.nvidia.com/feed/",
    "Meta": "https://about.fb.com/news/category/technologies/meta/feed/",
    "Samsung": "https://news.samsung.com/global/feed",
    "Mistral AI": "https://mistral.ai/news/rss",
    "Amazon AWS": "https://aws.amazon.com/blogs/machine-learning/feed/",
    "Apple": "https://www.apple.com/newsroom/rss-feed.rss",
    "IBM": "https://newsroom.ibm.com/press-releases-artificial-intelligence?pagetemplate=rss",
    "Ollama": "https://ollama.com/blog/rss.xml",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "ComfyUI": "https://blog.comfy.org/feed.xml",
    "GitHub Copilot": "https://github.blog/ai-and-ml/github-copilot/feed/",
    "GitHub Changelog": "https://github.blog/changelog/feed/",
    "Google Research": "https://research.google/blog/rss/",
    "Salesforce": "https://www.salesforce.com/news/feed/",
    "Databricks": "https://www.databricks.com/feed",
    "ElevenLabs": "https://elevenlabs.io/blog/rss.xml",
    "Anthropic": "https://www.anthropic.com/api/feed/q4",
    "Adobe Developer": "https://blog.developer.adobe.com/rss.xml",
    "Qualcomm": "https://www.qualcomm.com/rss/releases/rss.xml",
    "Alibaba Qwen": "https://qwen.ai/research/rss",
}

HTML_SOURCES = {
    "DeepSeek": "https://www.deepseek.com/",
    "MiniMax": "https://www.minimax.io/",
    "SenseTime": "https://www.sensetime.com/en",
}

MAX_AGE_HOURS = 72
MAX_FETCH_WORKERS = 6
CONFIG_PATH = Path(__file__).with_name("config.json")

CORE_TOPICS = (
    "artificial intelligence",
    "machine learning",
    "large language model",
    "language model",
    "ai model",
    "ai models",
    "foundation model",
    "frontier model",
    "reasoning model",
    "multimodal model",
    "llm",
    "ai agent",
    "ai agents",
    "generative ai",
    "chatgpt",
    "microsoft copilot",
    "google gemini",
    "anthropic claude",
)
TECH_TOPICS = (
    "robotics",
    "robot",
    "quantum computing",
    "quantum computer",
    "ai chip",
    "ai chips",
    "processor",
    "autonomous system",
    "autonomous vehicle",
    "automation",
)
CHINESE_TOPICS = (
    "人工智能",
    "大语言模型",
    "大型语言模型",
    "机器学习",
    "人工智慧",
)
CHINESE_TECH_TOPICS = (
    "机器人",
    "机器人技术",
    "量子计算",
    "自动化",
)
COMPANY_NAMES = ("openai", "microsoft", "google", "anthropic")
STRONG_INNOVATION = (
    "breakthrough",
    "first-of-its-kind",
    "world first",
    "new model",
    "new ai",
    "new chip",
    "new processor",
    "new capability",
    "novel",
    "discovers",
    "discovery",
)
CHINESE_STRONG_INNOVATION = (
    "突破",
    "首个",
    "首款",
    "新模型",
)
DEVELOPMENT_CUES = (
    "launch",
    "release",
    "announc",
    "debut",
    "introduc",
    "unveil",
    "develop",
    "demonstrat",
    "achiev",
    "discover",
    "breakthrough",
    "new ",
    "first",
    "upgrade",
    "enable",
)
CHINESE_DEVELOPMENT_CUES = (
    "发布",
    "推出",
    "发布新",
    "发布了",
    "发布首",
    "推出新",
)
EXCLUSION_TOPICS = (
    "lawsuit",
    "sues",
    "court",
    "legal battle",
    "election",
    "politic",
    "scandal",
    "criminal",
    "arrest",
    "advertisement",
    "sponsored",
    "earnings",
    "quarterly results",
    "revenue",
    "stock",
    "routine update",
    "security patch",
    "software update",
    "feature update",
    "app update",
    "new feature",
    "adds a feature",
)
PRACTICAL_SIGNALS = (
    "in production",
    "available now",
    "real-world",
    "real world",
    "deployed",
    "industrial",
    "medical",
    "healthcare",
    "solves",
    "reduces",
    "automates",
    "application",
)
FUTURE_SIGNALS = (
    "next-generation",
    "next generation",
    "scalability",
    "future of",
    "long-term",
    "enables",
    "opens the door",
    "new capability",
)


def _published_date(value):
    try:
        published_date = parsedate_to_datetime(value)
    except (ValueError, TypeError, OverflowError):
        try:
            published_date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError, OverflowError, AttributeError):
            return None

    try:
        if published_date.tzinfo is None:
            published_date = published_date.replace(tzinfo=timezone.utc)
        return published_date.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _news_key(link):
    try:
        parts = urllib.parse.urlsplit(link.strip())
    except ValueError:
        return ""
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    query = [
        (key, value)
        for key, value in query
        if not key.casefold().startswith("utm_")
        and key.casefold() not in {"fbclid", "gclid"}
    ]
    return urllib.parse.urlunsplit(
        (
            parts.scheme.casefold(),
            parts.netloc.casefold(),
            parts.path.rstrip("/"),
            urllib.parse.urlencode(sorted(query)),
            "",
        )
    )


def _element_text(element, *names):
    for child in element:
        if child.tag.rsplit("}", 1)[-1] in names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return None


def _feed_items(root):
    channel = next(
        (element for element in root if element.tag.rsplit("}", 1)[-1] == "channel"),
        None,
    )
    if channel is not None:
        return [
            element for element in channel
            if element.tag.rsplit("}", 1)[-1] == "item"
        ]
    if root.tag.rsplit("}", 1)[-1] == "feed":
        return [element for element in root if element.tag.rsplit("}", 1)[-1] == "entry"]
    return None


def _item_link(item):
    link = _element_text(item, "link")
    if link:
        return link
    for element in item:
        if element.tag.rsplit("}", 1)[-1] == "link":
            href = element.attrib.get("href")
            if href and element.attrib.get("rel", "alternate") == "alternate":
                return href.strip()
    return None


def _is_http_url(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        return parsed.scheme.casefold() in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def _json_feed_items(content, include_invalid=False):
    document = json.loads(content)
    if not isinstance(document, dict) or document.get("version") not in {
        "https://jsonfeed.org/version/1",
        "https://jsonfeed.org/version/1.1",
    }:
        raise ValueError("JSON response is not a supported JSON Feed document")
    items = document.get("items")
    if not isinstance(items, list):
        raise ValueError("JSON Feed document must contain an items array")

    normalized = []
    for item in items:
        if include_invalid:
            if not isinstance(item, dict):
                normalized.append(
                    {"title": None, "link": None, "published": None, "description": ""}
                )
                continue
            title = item.get("title")
            links = (item.get("url"), item.get("external_url"))
            link = next(
                (value.strip() for value in links if _is_http_url(value)),
                next((value for value in links if value), None),
            )
            dates = (item.get("date_published"), item.get("date_modified"))
            published = next(
                (
                    value
                    for value in dates
                    if isinstance(value, str) and _published_date(value) is not None
                ),
                next((value for value in dates if value), None),
            )
            description = (
                item.get("summary")
                or item.get("content_text")
                or item.get("content_html")
                or ""
            )
            normalized.append(
                {
                    "title": title,
                    "link": link,
                    "published": published,
                    "description": description if isinstance(description, str) else "",
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        link = next(
            (
                value.strip()
                for value in (item.get("url"), item.get("external_url"))
                if _is_http_url(value)
            ),
            None,
        )
        if link is None:
            continue
        published = next(
            (
                value
                for value in (item.get("date_published"), item.get("date_modified"))
                if isinstance(value, str) and _published_date(value) is not None
            ),
            None,
        )
        if published is None:
            continue
        description = (
            item.get("summary")
            or item.get("content_text")
            or item.get("content_html")
            or ""
        )
        normalized.append(
            {
                "title": title.strip(),
                "link": link,
                "published": published,
                "description": description if isinstance(description, str) else "",
            }
        )
    return normalized


def _parse_feed_items(content, include_invalid_json=False):
    if content.lstrip().startswith(b"{"):
        return _json_feed_items(content, include_invalid=include_invalid_json)

    root = ET.fromstring(content)
    items = _feed_items(root)
    if items is None:
        raise ET.ParseError("RSS channel or Atom feed element not found")

    return [
        {
            "title": _element_text(item, "title"),
            "link": _item_link(item),
            "published": _element_text(
                item, "pubDate", "published", "updated", "date", "created"
            ),
            "description": _element_text(
                item, "description", "summary", "content", "encoded"
            ) or "",
        }
        for item in items
    ]


def _fetch_source_diagnostic(source):
    source_name, url = source
    if source_name in HTML_SOURCES:
        try:
            items, error = html_news_sources.fetch_html_source(
                source_name, url, include_invalid=True
            )
            return source_name, items, error, "HTML"
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            ValueError,
        ) as error:
            return source_name, None, f"{type(error).__name__}: {error}", "HTML"
    try:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "AI-News-Engine/1.0"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise ValueError(f"unexpected HTTP status {response.status}")
            content = response.read()
        if content.lstrip().startswith(b"{"):
            feed_format = "JSON Feed"
        else:
            root = ET.fromstring(content)
            root_name = root.tag.rsplit("}", 1)[-1].casefold()
            feed_format = "Atom" if root_name == "feed" else "RSS"
        items = _parse_feed_items(content, include_invalid_json=True)
        return source_name, items, None, feed_format
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        ET.ParseError,
        ValueError,
    ) as error:
        return source_name, None, f"{type(error).__name__}: {error}", "unknown"


def _fetch_source(source):
    source_name, url = source
    try:
        if source_name in HTML_SOURCES:
            items, error = html_news_sources.fetch_html_source(
                source_name, url
            )
            if error is not None:
                return source_name, None, error
            return source_name, items, None
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "AI-News-Engine/1.0"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise ValueError(f"unexpected HTTP status {response.status}")
            items = _parse_feed_items(response.read())
        return source_name, items, None
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        ET.ParseError,
        ValueError,
    ) as error:
        return source_name, None, f"{type(error).__name__}: {error}"


def _normalized_text(value):
    value = html.unescape(value or "").casefold()
    value = re.sub(r"<[^>]*>", " ", value)
    return " ".join(re.findall(r"\w+", value))


def _contains_phrase(text, phrase):
    normalized_phrase = " ".join(re.findall(r"\w+", phrase.casefold()))
    if re.search(r"[^\x00-\x7f]", normalized_phrase):
        compact_phrase = "".join(normalized_phrase.split())
        return bool(compact_phrase and compact_phrase in text)
    return bool(normalized_phrase and re.search(
        rf"(?<!\w){re.escape(normalized_phrase)}(?!\w)", text
    ))


def _news_score(title, description, published_date, now, topics):
    """Return a transparent relevance/innovation score, or None for irrelevant items."""
    text = _normalized_text(f"{title} {description}")
    title_text = _normalized_text(title)
    core_match = any(
        _contains_phrase(text, topic)
        for topic in (*CORE_TOPICS, *CHINESE_TOPICS)
    )
    technical_match = any(
        _contains_phrase(text, topic)
        for topic in (*TECH_TOPICS, *CHINESE_TECH_TOPICS)
    )
    company_match = any(_contains_phrase(text, name) for name in COMPANY_NAMES)
    provider_model = company_match and any(
        _contains_phrase(text, term) for term in ("model", "models")
    )
    configured_topics = [
        topic for topic in topics
        if _normalized_text(topic) not in COMPANY_NAMES
    ]
    configured_match = any(_contains_phrase(text, topic) for topic in configured_topics)
    breakthrough_match = any(_contains_phrase(text, phrase) for phrase in (
        "technology breakthrough", "technological breakthrough", "scientific breakthrough",
        "major discovery", "new technology",
    ))

    relevance = 5 if core_match or provider_model else 4 if technical_match else 0
    if configured_match:
        relevance = max(relevance, 3)
    if breakthrough_match:
        relevance = max(relevance, 3)

    strong_novelty = any(
        _contains_phrase(text, cue)
        for cue in (*STRONG_INNOVATION, *CHINESE_STRONG_INNOVATION)
    )
    development = strong_novelty or any(
        cue in text
        for cue in (*DEVELOPMENT_CUES, *CHINESE_DEVELOPMENT_CUES)
    )
    novelty = 4 if strong_novelty else 2 if development else 0
    significance = 3 if any(
        _contains_phrase(text, cue)
        for cue in ("breakthrough", "major discovery", "world first", "first-of-its-kind", "record")
    ) else 1 if _contains_phrase(text, "new") and (core_match or technical_match) else 0
    practical = min(2, sum(_contains_phrase(text, signal) for signal in PRACTICAL_SIGNALS))
    future = min(2, sum(_contains_phrase(text, signal) for signal in FUTURE_SIGNALS))
    age_hours = (now - published_date).total_seconds() / 3600
    recency = 3 if age_hours <= 24 else 2 if age_hours <= 48 else 1

    excluded = any(_contains_phrase(text, term) for term in EXCLUSION_TOPICS)
    if company_match and not (core_match or technical_match or breakthrough_match):
        return None
    if relevance < 3 or novelty == 0:
        return None
    if excluded and not (relevance >= 4 and strong_novelty and significance >= 3):
        return None
    if len(title_text) < 3:
        return None

    return relevance + novelty + significance + practical + future + recency


def _load_preferences():
    with CONFIG_PATH.open(encoding="utf-8") as file:
        config = json.load(file)
    limit = config.get("news_per_day")
    topics = config.get("topics")
    if type(limit) is not int or limit < 1:
        raise ValueError("config.json news_per_day must be a positive integer")
    if not isinstance(topics, list) or not all(isinstance(topic, str) for topic in topics):
        raise ValueError("config.json topics must be a list of strings")
    return limit, topics


def fetch_news(sources=None, output_path="news.json", now=None, archive_path="news_archive.json"):
    """Fetch recent RSS, Atom, and JSON Feed items and save a status report."""
    sources = SOURCES if sources is None else sources
    news_limit, topics = _load_preferences()
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)
    dated_news = []
    errors = {}
    archive_records = []

    print("🔎 Шукаємо новини за останні 72 години...")

    source_list = list(sources.items())
    if source_list:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(MAX_FETCH_WORKERS, len(source_list))
        ) as executor:
            fetched_sources = list(executor.map(_fetch_source, source_list))
    else:
        fetched_sources = []

    for source_name, items, error in fetched_sources:
        print(f"\n📡 Джерело: {source_name}")
        if error is not None:
            errors[source_name] = error
            print(f"❌ Помилка джерела {source_name}: {error}")
            continue

        for item in items:
            title = item["title"]
            link = item["link"]
            published = item["published"]
            if not title or not link or not published:
                continue
            published_date = _published_date(published)
            if published_date is None:
                continue
            title = title.strip()
            score = _news_score(
                title, item["description"], published_date, now, topics
            )
            archive_records.append(
                {
                    "source": source_name,
                    "title": title,
                    "link": link.strip(),
                    "published": published,
                    "description": item.get("description", ""),
                    "importance_score": score,
                    "status": "archived",
                }
            )
            if not cutoff <= published_date <= now:
                continue
            if score is None:
                continue
            dated_news.append(
                (
                    score,
                    published_date,
                    {
                        "source": source_name,
                        "title": title,
                        "link": link.strip(),
                        "published": published,
                    },
                )
            )

    dated_news.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    news = []
    seen_links = set()
    seen_titles = set()
    for _, _, item in dated_news:
        link_key = _news_key(item["link"])
        title_key = " ".join(re.findall(r"\w+", item["title"].casefold()))
        if not link_key or link_key in seen_links or not title_key or title_key in seen_titles:
            continue
        seen_links.add(link_key)
        seen_titles.add(title_key)
        news.append(item)
        if len(news) == news_limit:
            break

    archive_enabled = (
        archive_path is not None
        and (
            str(output_path) == "news.json"
            or archive_path != "news_archive.json"
        )
    )
    if archive_enabled:
        selected_keys = set()
        for item in news:
            link_key = news_archive.canonical_link(item["link"])
            title_key = news_archive.title_key(item["title"])
            if link_key and title_key:
                selected_keys.add((link_key, title_key))
        for record in archive_records:
            keys = (
                news_archive.canonical_link(record["link"]),
                news_archive.title_key(record["title"]),
            )
            if keys in selected_keys:
                record["status"] = "daily_selected"
        try:
            news_archive.merge_archive(
                archive_records,
                archive_path=(
                    archive_path
                    if archive_path != "news_archive.json"
                    else "news_archive.json"
                ),
                now=now,
            )
        except news_archive.ArchiveCorruptionError as error:
            print(f"\n⚠️ Архів новин пошкоджено або недоступний: {error}")

    if errors and len(errors) == len(sources):
        status = "all_sources_unavailable"
        print("\n❌ Усі джерела новин недоступні.")
    elif errors:
        status = "partial_success"
        print(f"\n⚠️ Частковий успіх: недоступні джерела: {', '.join(errors)}.")
    elif not news:
        status = "no_recent_news"
        print("ℹ️ Успіх: новин за останні 72 години немає.")
    else:
        status = "success"

    result = {"status": status, "news": news, "errors": errors}
    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=4)

    print(f"\n✅ Збережено {len(news)} актуальних новин")
    for item in news:
        print(f"\n📰 {item['title']}\n📅 {item['published']}\n🔗 {item['link']}")

    return result


def main():
    result = fetch_news()
    return 1 if result["status"] == "all_sources_unavailable" else 0


if __name__ == "__main__":
    sys.exit(main())
