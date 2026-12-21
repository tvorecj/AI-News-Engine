import http.client
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime


SOURCES = {
    "Microsoft": "https://blogs.microsoft.com/feed/",
    "OpenAI": "https://openai.com/news/rss.xml",
}

MAX_AGE_HOURS = 72


def _published_date(value):
    try:
        published_date = parsedate_to_datetime(value)
        if published_date.tzinfo is None:
            published_date = published_date.replace(tzinfo=timezone.utc)
        return published_date.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _news_key(link):
    return urllib.parse.urldefrag(link.strip())[0].rstrip("/")


def fetch_news(sources=None, output_path="news.json", now=None):
    """Fetch recent RSS items, save a status report, and return that report."""
    sources = SOURCES if sources is None else sources
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)
    dated_news = []
    errors = {}
    seen_links = set()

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
            channel = root.find("./channel")
            if channel is None:
                raise ET.ParseError("RSS channel element not found")

            for item in channel.findall("item"):
                title = item.findtext("title")
                link = item.findtext("link")
                published = item.findtext("pubDate")
                if not title or not link or not published:
                    continue

                published_date = _published_date(published)
                if published_date is None or not cutoff <= published_date <= now:
                    continue

                key = _news_key(link)
                if not key or key in seen_links:
                    continue

                seen_links.add(key)
                dated_news.append(
                    (
                        published_date,
                        {
                            "source": source_name,
                            "title": title.strip(),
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

    dated_news.sort(key=lambda entry: entry[0], reverse=True)
    news = [item for _, item in dated_news]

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
