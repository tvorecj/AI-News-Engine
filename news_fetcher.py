import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
import json


SOURCES = {
    "Microsoft": "https://blogs.microsoft.com/feed/",
    "OpenAI": "https://openai.com/news/rss.xml",
}


def fetch_news():
    print("🔎 Починаємо збір технологічних новин...")

    all_news = []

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

            items = root.findall("./channel/item")[:5]

            for item in items:
                title = item.findtext("title")
                link = item.findtext("link")
                published = item.findtext("pubDate")

                news_item = {
                    "source": source_name,
                    "title": title,
                    "link": link,
                    "published": published
                }

                all_news.append(news_item)

                print("\n📰", title)
                print("🔗", link)

        except (urllib.error.URLError, ET.ParseError) as error:
            print(f"❌ Помилка джерела {source_name}: {error}")
            continue

    with open("news.json", "w", encoding="utf-8") as file:
        json.dump(all_news, file, ensure_ascii=False, indent=4)

    print(f"\n✅ Збережено {len(all_news)} новин у news.json")


fetch_news()
