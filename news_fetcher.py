import urllib.request
import xml.etree.ElementTree as ET


def fetch_news():
    print("🔎 Шукаємо технологічні новини...")

    url = "https://hnrss.org/frontpage"

    with urllib.request.urlopen(url, timeout=15) as response:
        xml_data = response.read()

    root = ET.fromstring(xml_data)

    for item in root.findall("./channel/item")[:5]:
        title = item.findtext("title")
        link = item.findtext("link")

        print("\n📰", title)
        print("🔗", link)


fetch_news()
