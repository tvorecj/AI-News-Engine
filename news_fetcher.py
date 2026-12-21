import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
import json


SOURCES = {
    "Microsoft": "https://blogs.microsoft.com/feed/",
    "OpenAI": "https://openai.com/news/rss.xml",
}

MAX_AGE_HOURS = 72


def fetch_news():
    print("🔎 Шукаємо новини за останні 72 години...")

    all_news = []
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)

    for source_name, url in SOURCES.items():
        print(f"\n📡 Джерело: {source_name}")

        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "AI-News-Engine/1.0"}
            )

            with urllib.request.urlopen(request, timeout=30) as response:
                xml_data = response.read()

            root = ET.fromstring(xml_data)
            items = root.findall("./channel/item")

            for item in items:
                title = item.findtext("title")
                link = item.findtext("link")
                published = item.findtext("pubDate")

                if not published:
                    continue

                try:
                    published_date = parsedate_to_datetime(published)

                    if published_date.tzinfo is None:
                        published_date = published_date.replace(
                            tzinfo=timezone.utc
                        )

                    published_date = published_date.astimezone(timezone.utc)

                except (ValueError, TypeError, OverflowError):
                    continue

                if not cutoff <= published_date <= now:
                    continue

                news_item = {
                    "source": source_name,
                    "title": title,
                    "link": link,
                    "published": published
                }

                all_news.append(news_item)

                print("\n📰", title)
                print("📅", published)
                print("🔗", link)

        except (urllib.error.URLError, ET.ParseError) as error:
            print(f"❌ Помилка джерела {source_name}: {error}")
            continue

    with open("news.json", "w", encoding="utf-8") as file:
        json.dump(all_news, file, ensure_ascii=False, indent=4)

    print(f"\n✅ Збережено {len(all_news)} актуальних новин")

    if not all_news:
        print("ℹ️ За останні 72 години новин не знайдено.")


fetch_news()
