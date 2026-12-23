import http.client
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


SOURCES = {
    "Microsoft": "https://blogs.microsoft.com/feed/",
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/technology-lab",
    "TechCrunch": "https://techcrunch.com/feed/",
    "The Verge": "https://www.theverge.com/rss/index.xml",
}

MAX_AGE_HOURS = 72
CONFIG_PATH = Path(__file__).with_name("config.json")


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
        if child.tag.rsplit("}", 1)[-1] in names and child.text:
            return child.text.strip()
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


def _topic_score(title, topics):
    title_words = set(re.findall(r"\w+", title.casefold()))
    normalized_title = " ".join(re.findall(r"\w+", title.casefold()))
    score = 0
    for topic in topics:
        topic_words = re.findall(r"\w+", topic.casefold())
        if topic_words and " ".join(topic_words) in normalized_title:
            score += 2
        elif title_words.intersection(topic_words):
            score += 1
    return score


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


def fetch_news(sources=None, output_path="news.json", now=None):
    """Fetch recent RSS items, save a status report, and return that report."""
    sources = SOURCES if sources is None else sources
    news_limit, topics = _load_preferences()
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)
    dated_news = []
    errors = {}

    print("🔎 Шукаємо новини за останні 72 години...")

    for source_name, url in sources.items():
        print(f"\n📡 Джерело: {source_name}")

        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "AI-News-Engine/1.0"},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                xml_data = response.read()

            root = ET.fromstring(xml_data)
            items = _feed_items(root)
            if items is None:
                raise ET.ParseError("RSS channel element not found")

            for item in items:
                title = _element_text(item, "title")
                link = _item_link(item)
                published = _element_text(item, "pubDate", "published", "updated", "date")
                if not title or not link or not published:
                    continue

                published_date = _published_date(published)
                if published_date is None or not cutoff <= published_date <= now:
                    continue

                title = title.strip()
                dated_news.append(
                    (
                        _topic_score(title, topics),
                        published_date,
                        {
                            "source": source_name,
                            "title": title,
                            "link": link.strip(),
                            "published": published,
                        },
                    )
                )
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            ET.ParseError,
            ValueError,
        ) as error:
            errors[source_name] = f"{type(error).__name__}: {error}"
            print(f"❌ Помилка джерела {source_name}: {errors[source_name]}")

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
