import threading
import time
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
        self.status = 200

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
                "Google Research": "https://research.google/blog/rss/",
                "Salesforce": "https://www.salesforce.com/news/feed/",
                "Databricks": "https://www.databricks.com/feed",
                "ElevenLabs": "https://elevenlabs.io/blog/rss.xml",
                "Anthropic": "https://www.anthropic.com/api/feed/q4",
                "Adobe Developer": "https://blog.developer.adobe.com/rss.xml",
                "Qualcomm": "https://www.qualcomm.com/rss/releases/rss.xml",
                "Alibaba Qwen": "https://qwen.ai/research/rss",
            },
        )
        self.assertEqual(
            news_fetcher.HTML_SOURCES,
            {
                "DeepSeek": "https://www.deepseek.com/",
                "MiniMax": "https://www.minimax.io/",
                "SenseTime": "https://www.sensetime.com/en",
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

    def test_qwen_rss_feed_is_supported(self):
        source = "https://qwen.ai/research/rss"
        result = self.fetch(
            {"Alibaba Qwen": source},
            {
                source: FakeResponse(
                    rss_feed(
                        [
                            (
                                "发布新大型语言模型",
                                "https://qwen.ai/research/new-model",
                                rfc_date(NOW),
                                "人工智能新模型现已发布。",
                            )
                        ]
                    )
                )
            },
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["errors"], {})
        self.assertEqual(
            [item["title"] for item in result["news"]],
            ["发布新大型语言模型"],
        )

    def test_html_sources_are_integrated_through_one_normalized_fetch_path(self):
        def html_fetch(source_name, site_url):
            return [
                {
                    "title": f"{source_name} 发布新机器人模型",
                    "link": f"{site_url.rstrip('/')}/news/{source_name.lower()}",
                    "published": NOW.isoformat(),
                    "description": "人工智能机器人突破。",
                }
            ], None

        sources = dict(news_fetcher.HTML_SOURCES)
        with patch.object(
            news_fetcher.html_news_sources,
            "fetch_html_source",
            side_effect=html_fetch,
        ):
            result = news_fetcher.fetch_news(
                sources=sources,
                output_path=self.output_path,
                now=NOW,
            )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["errors"], {})
        self.assertLessEqual(len(result["news"]), 3)
        self.assertEqual(
            {item["source"] for item in result["news"]},
            {"DeepSeek", "MiniMax", "SenseTime"},
        )

    def test_partial_html_source_failure_does_not_stop_other_sources(self):
        def html_fetch(source_name, site_url):
            if source_name == "DeepSeek":
                return None, "OSError: temporary failure"
            return [
                {
                    "title": f"{source_name} 发布新模型",
                    "link": f"{site_url.rstrip('/')}/news/model",
                    "published": NOW.isoformat(),
                    "description": "人工智能新模型。",
                }
            ], None

        sources = dict(news_fetcher.HTML_SOURCES)
        with patch.object(
            news_fetcher.html_news_sources,
            "fetch_html_source",
            side_effect=html_fetch,
        ):
            result = news_fetcher.fetch_news(
                sources=sources,
                output_path=self.output_path,
                now=NOW,
            )

        self.assertEqual(result["status"], "partial_success")
        self.assertIn("DeepSeek", result["errors"])
        self.assertEqual(
            {item["source"] for item in result["news"]},
            {"MiniMax", "SenseTime"},
        )

    def test_json_feed_is_supported_and_emits_the_standard_news_shape(self):
        source = "https://json.test/feed.json"
        feed = {
            "version": "https://jsonfeed.org/version/1.1",
            "title": "Technology feed",
            "items": [
                {
                    "title": "OpenAI unveils a new AI model",
                    "url": "https://news.test/openai-model",
                    "date_published": NOW.isoformat(),
                    "summary": "A new AI model is available now.",
                },
                {
                    "title": "Researchers achieve a breakthrough in quantum computing",
                    "external_url": "https://news.test/quantum",
                    "date_modified": NOW.isoformat(),
                    "content_text": "Researchers announce a breakthrough.",
                },
            ],
        }

        result = self.fetch(
            {"JSON Feed": source},
            {source: FakeResponse(json.dumps(feed).encode("utf-8"))},
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["errors"], {})
        self.assertEqual(
            [item["link"] for item in result["news"]],
            ["https://news.test/openai-model", "https://news.test/quantum"],
        )
        self.assertEqual(
            set(result["news"][0]), {"source", "title", "link", "published"}
        )
        self.assertEqual(
            json.loads(self.output_path.read_text(encoding="utf-8")),
            result,
        )

    def fetch_json_feed(self, items):
        source = "https://json.test/feed.json"
        feed = {
            "version": "https://jsonfeed.org/version/1.1",
            "items": items,
        }
        return self.fetch(
            {"JSON Feed": source},
            {source: FakeResponse(json.dumps(feed).encode("utf-8"))},
        )

    def test_skips_json_feed_items_with_invalid_title_url_or_date(self):
        valid_item = {
            "title": "OpenAI unveils a new AI model",
            "url": "https://news.test/openai-model",
            "date_published": NOW.isoformat(),
        }
        invalid_items = [
            {**valid_item, "title": 42},
            {**valid_item, "url": 42},
            {**valid_item, "url": "javascript:alert(1)"},
            {**valid_item, "date_published": "not-a-date"},
        ]

        result = self.fetch_json_feed(invalid_items)

        self.assertEqual(result["status"], "no_recent_news")
        self.assertEqual(result["news"], [])
        self.assertEqual(result["errors"], {})

    def test_valid_json_feed_items_survive_malformed_neighbor_items(self):
        valid_item = {
            "title": "OpenAI unveils a new AI model",
            "url": "https://news.test/openai-model",
            "date_published": NOW.isoformat(),
        }
        invalid_items = [
            {**valid_item, "title": []},
            {**valid_item, "url": None},
            {**valid_item, "date_published": {"year": 2027}},
            "not-an-item-object",
        ]

        result = self.fetch_json_feed([*invalid_items, valid_item])

        self.assertEqual(result["errors"], {})
        self.assertEqual(
            [item["title"] for item in result["news"]],
            ["OpenAI unveils a new AI model"],
        )

    def test_empty_source_list_writes_an_empty_success_document(self):
        result = self.fetch({}, {})

        self.assertEqual(
            result, {"status": "no_recent_news", "news": [], "errors": {}}
        )
        self.assertEqual(
            json.loads(self.output_path.read_text(encoding="utf-8")),
            result,
        )

    def test_fetches_sources_with_at_most_six_workers(self):
        sources = {
            f"Feed {index}": f"https://feed{index}.test/rss"
            for index in range(10)
        }
        active_requests = 0
        peak_requests = 0
        lock = threading.Lock()

        def open_url(request, timeout):
            nonlocal active_requests, peak_requests
            with lock:
                active_requests += 1
                peak_requests = max(peak_requests, active_requests)
            time.sleep(0.02)
            with lock:
                active_requests -= 1
            return FakeResponse(rss_feed([]))

        with patch.object(
            news_fetcher.urllib.request, "urlopen", side_effect=open_url
        ):
            result = news_fetcher.fetch_news(
                sources=sources,
                output_path=self.output_path,
                now=NOW,
            )

        self.assertEqual(result["status"], "no_recent_news")
        self.assertEqual(result["errors"], {})
        self.assertGreater(peak_requests, 1)
        self.assertLessEqual(peak_requests, 6)


if __name__ == "__main__":
    unittest.main()
