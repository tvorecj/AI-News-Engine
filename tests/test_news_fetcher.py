import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import news_fetcher


NOW = datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self):
        return self.content


def rss_feed(items):
    xml_items = ""
    for item in items:
        title, link, published = item[:3]
        description = item[3] if len(item) > 3 else ""
        xml_items += (
            "<item>"
            f"<title>{title}</title>"
            f"<link>{link}</link>"
            f"<pubDate>{published}</pubDate>"
            f"<description>{description}</description>"
            "</item>"
        )
    return f"<rss><channel>{xml_items}</channel></rss>".encode()


def atom_feed(items):
    entries = "".join(
        "<entry>"
        f"<title>{title}</title>"
        f'<link href="{link}" rel="alternate" />'
        f"<updated>{published}</updated>"
        "</entry>"
        for title, link, published in items
    )
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()


def rfc_date(value):
    return value.strftime("%a, %d %b %Y %H:%M:%S +0000")


class DefaultSourcesTests(unittest.TestCase):
    def test_default_sources_are_verified_official_feeds(self):
        self.assertEqual(
            news_fetcher.SOURCES,
            {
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
            },
        )


class FetchNewsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.output_path = Path(self.temp_dir.name) / "news.json"

    def tearDown(self):
        self.temp_dir.cleanup()

    def fetch(self, sources, responses):
        def open_url(request, timeout):
            response = responses[request.full_url]
            if isinstance(response, BaseException):
                raise response
            return response

        with patch.object(news_fetcher.urllib.request, "urlopen", side_effect=open_url):
            return news_fetcher.fetch_news(
                sources=sources,
                output_path=self.output_path,
                now=NOW,
            )

    def test_partial_source_failure_is_recorded_and_other_source_is_processed(self):
        sources = {"Microsoft": "https://microsoft.test/rss", "OpenAI": "https://openai.test/rss"}
        responses = {
            sources["Microsoft"]: OSError("connection failed"),
            sources["OpenAI"]: FakeResponse(
                rss_feed(
                    [("OpenAI unveils a new AI model", "https://openai.test/story", rfc_date(NOW))]
                )
            ),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "partial_success")
        self.assertEqual(result["errors"], {"Microsoft": "OSError: connection failed"})
        self.assertEqual([item["source"] for item in result["news"]], ["OpenAI"])
        self.assertEqual(set(result), {"status", "news", "errors"})
        self.assertEqual(
            set(result["news"][0]), {"source", "title", "link", "published"}
        )
        self.assertEqual(json.loads(self.output_path.read_text())["errors"], result["errors"])

    def test_all_sources_unavailable_is_reported_in_json_and_fails_main(self):
        sources = {"Microsoft": "https://microsoft.test/rss", "OpenAI": "https://openai.test/rss"}
        responses = {url: OSError("unavailable") for url in sources.values()}

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "all_sources_unavailable")
        self.assertEqual(set(result["errors"]), set(sources))
        self.assertEqual(len(result["errors"]), 2)
        with patch.object(news_fetcher, "fetch_news", return_value=result):
            self.assertEqual(news_fetcher.main(), 1)

    def test_no_recent_news_is_distinct_and_72_hour_boundary_is_included(self):
        sources = {"Microsoft": "https://microsoft.test/rss"}
        boundary = NOW - timedelta(hours=72)
        old = boundary - timedelta(seconds=1)
        future = NOW + timedelta(seconds=1)
        responses = {
            sources["Microsoft"]: FakeResponse(
                rss_feed(
                    [
                        ("New AI model at boundary", "https://news.test/boundary", rfc_date(boundary)),
                        ("New AI model too old", "https://news.test/old", rfc_date(old)),
                        ("New AI model future", "https://news.test/future", rfc_date(future)),
                        ("New AI model malformed link", "https://[invalid", rfc_date(NOW)),
                    ]
                )
            )
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual(
            [item["title"] for item in result["news"]], ["New AI model at boundary"]
        )
        empty_result = self.fetch(
            sources,
            {sources["Microsoft"]: FakeResponse(rss_feed([]))},
        )
        self.assertEqual(empty_result["status"], "no_recent_news")

    def test_duplicate_links_are_removed_and_news_is_sorted_newest_first(self):
        sources = {"Microsoft": "https://microsoft.test/rss", "OpenAI": "https://openai.test/rss"}
        earlier = NOW - timedelta(hours=12)
        later = NOW - timedelta(hours=1)
        responses = {
            sources["Microsoft"]: FakeResponse(
                rss_feed(
                    [
                        ("New AI model earlier", "https://news.test/earlier", rfc_date(earlier)),
                        (
                            "New AI model duplicate",
                            "https://news.test/story?utm_source=feed#section",
                            rfc_date(later),
                        ),
                    ]
                )
            ),
            sources["OpenAI"]: FakeResponse(
                rss_feed(
                    [
                        ("New AI model duplicate again", "https://news.test/story", rfc_date(later)),
                        ("New AI model latest", "https://news.test/latest", rfc_date(NOW)),
                    ]
                )
            ),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual(
            [item["title"] for item in result["news"]],
            ["New AI model latest", "New AI model duplicate", "New AI model earlier"],
        )

    def test_duplicate_titles_are_removed_even_when_links_differ(self):
        sources = {"Feed": "https://feed.test/rss"}
        items = [
            ("New AI model launches", "https://news.test/first", rfc_date(NOW)),
            ("New AI model launches!", "https://news.test/second", rfc_date(NOW)),
        ]

        result = self.fetch(
            sources, {sources["Feed"]: FakeResponse(rss_feed(items))}
        )

        self.assertEqual(len(result["news"]), 1)

    def test_selects_three_most_relevant_items_and_deduplicates_titles_and_tracking_urls(self):
        sources = {"Feed": "https://feed.test/rss"}
        responses = {
            sources["Feed"]: FakeResponse(
                rss_feed(
                    [
                        ("General update", "https://news.test/general", rfc_date(NOW)),
                        (
                            "Researchers achieve a robotics breakthrough",
                            "https://news.test/robotics",
                            rfc_date(NOW - timedelta(hours=24)),
                        ),
                        (
                            "Microsoft Copilot unveils a new robotics model",
                            "https://news.test/copilot?utm_source=feed",
                            rfc_date(NOW - timedelta(hours=36)),
                        ),
                        (
                            "Windows update",
                            "https://news.test/windows",
                            rfc_date(NOW - timedelta(hours=12)),
                        ),
                        (
                            "Windows update!",
                            "https://news.test/windows-copy",
                            rfc_date(NOW - timedelta(hours=1)),
                        ),
                    ]
                )
            )
        }

        result = self.fetch(sources, responses)

        self.assertEqual(
            [item["title"] for item in result["news"]],
            [
                "Researchers achieve a robotics breakthrough",
                "Microsoft Copilot unveils a new robotics model",
            ],
        )
        self.assertEqual(len(result["news"]), 2)

    def test_selects_new_ai_models_and_technology_breakthroughs(self):
        sources = {"Feed": "https://feed.test/rss"}
        items = [
            ("OpenAI introduces a new AI model", "https://news.test/model", rfc_date(NOW)),
            (
                "Researchers achieve a breakthrough in quantum computing",
                "https://news.test/quantum",
                rfc_date(NOW - timedelta(hours=2)),
            ),
            ("Google faces a lawsuit", "https://news.test/lawsuit", rfc_date(NOW)),
        ]

        result = self.fetch(
            sources, {sources["Feed"]: FakeResponse(rss_feed(items))}
        )

        self.assertEqual(
            [item["title"] for item in result["news"]],
            [
                "Researchers achieve a breakthrough in quantum computing",
                "OpenAI introduces a new AI model",
            ],
        )

    def test_uses_description_for_topic_and_practical_value_ranking(self):
        sources = {"Feed": "https://feed.test/rss"}
        items = [
            (
                "Researchers reveal a new platform",
                "https://news.test/platform",
                rfc_date(NOW),
                "A new machine learning model is available now for medical applications.",
            ),
            (
                "Researchers reveal a new platform",
                "https://news.test/other",
                rfc_date(NOW),
                "The platform is available now for medical applications.",
            ),
        ]

        result = self.fetch(
            sources, {sources["Feed"]: FakeResponse(rss_feed(items))}
        )

        self.assertEqual(
            [item["link"] for item in result["news"]],
            ["https://news.test/platform"],
        )

    def test_rejects_ordinary_legal_and_political_news(self):
        sources = {"Feed": "https://feed.test/rss"}
        items = [
            ("Google faces a lawsuit over contracts", "https://news.test/legal", rfc_date(NOW)),
            ("Election campaign focuses on technology policy", "https://news.test/politics", rfc_date(NOW)),
            ("OpenAI reports quarterly earnings", "https://news.test/earnings", rfc_date(NOW)),
            ("Microsoft announces a new homepage", "https://news.test/company", rfc_date(NOW)),
            ("AI is mentioned in a general news roundup", "https://news.test/mention", rfc_date(NOW)),
        ]

        result = self.fetch(
            sources, {sources["Feed"]: FakeResponse(rss_feed(items))}
        )

        self.assertEqual(result["news"], [])
        self.assertEqual(result["status"], "no_recent_news")

    def test_returns_exactly_the_available_relevant_items_up_to_configured_limit(self):
        sources = {"Feed": "https://feed.test/rss"}
        for count in range(4):
            items = [
                (
                    f"OpenAI unveils new AI model {index}",
                    f"https://news.test/model-{index}",
                    rfc_date(NOW - timedelta(minutes=index)),
                )
                for index in range(count)
            ]
            result = self.fetch(
                sources, {sources["Feed"]: FakeResponse(rss_feed(items))}
            )
            self.assertEqual(len(result["news"]), count)

    def test_atom_feed_is_supported_and_empty_rss_is_not_a_source_error(self):
        sources = {"Atom": "https://atom.test/feed", "RSS": "https://rss.test/feed"}
        responses = {
            sources["Atom"]: FakeResponse(
                atom_feed(
                    [("OpenAI unveils a new AI model", "https://news.test/ai", NOW.isoformat().replace("+00:00", "Z"))]
                )
            ),
            sources["RSS"]: FakeResponse(rss_feed([])),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["errors"], {})
        self.assertEqual(
            [item["title"] for item in result["news"]],
            ["OpenAI unveils a new AI model"],
        )


if __name__ == "__main__":
    unittest.main()
