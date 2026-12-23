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
    xml_items = "".join(
        "<item>"
        f"<title>{title}</title>"
        f"<link>{link}</link>"
        f"<pubDate>{published}</pubDate>"
        "</item>"
        for title, link, published in items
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
                rss_feed([("OpenAI update", "https://openai.test/story", rfc_date(NOW))])
            ),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "partial_success")
        self.assertEqual(result["errors"], {"Microsoft": "OSError: connection failed"})
        self.assertEqual([item["source"] for item in result["news"]], ["OpenAI"])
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
                        ("At boundary", "https://news.test/boundary", rfc_date(boundary)),
                        ("Too old", "https://news.test/old", rfc_date(old)),
                        ("Future", "https://news.test/future", rfc_date(future)),
                        ("Malformed link", "https://[invalid", rfc_date(NOW)),
                    ]
                )
            )
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual([item["title"] for item in result["news"]], ["At boundary"])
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
                        ("Earlier story", "https://news.test/earlier", rfc_date(earlier)),
                        (
                            "Duplicate story",
                            "https://news.test/story?utm_source=feed#section",
                            rfc_date(later),
                        ),
                    ]
                )
            ),
            sources["OpenAI"]: FakeResponse(
                rss_feed(
                    [
                        ("Duplicate again", "https://news.test/story", rfc_date(later)),
                        ("Latest story", "https://news.test/latest", rfc_date(NOW)),
                    ]
                )
            ),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual(
            [item["title"] for item in result["news"]],
            ["Latest story", "Duplicate story", "Earlier story"],
        )

    def test_selects_three_most_relevant_items_and_deduplicates_titles_and_tracking_urls(self):
        sources = {"Feed": "https://feed.test/rss"}
        responses = {
            sources["Feed"]: FakeResponse(
                rss_feed(
                    [
                        ("General update", "https://news.test/general", rfc_date(NOW)),
                        (
                            "Robotics breakthrough",
                            "https://news.test/robotics",
                            rfc_date(NOW - timedelta(hours=24)),
                        ),
                        (
                            "Microsoft Copilot Windows Robotics launch",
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
                "Microsoft Copilot Windows Robotics launch",
                "Windows update!",
                "Robotics breakthrough",
            ],
        )
        self.assertEqual(len(result["news"]), 3)

    def test_atom_feed_is_supported_and_empty_rss_is_not_a_source_error(self):
        sources = {"Atom": "https://atom.test/feed", "RSS": "https://rss.test/feed"}
        responses = {
            sources["Atom"]: FakeResponse(
                atom_feed(
                    [("AI news", "https://news.test/ai", NOW.isoformat().replace("+00:00", "Z"))]
                )
            ),
            sources["RSS"]: FakeResponse(rss_feed([])),
        }

        result = self.fetch(sources, responses)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["errors"], {})
        self.assertEqual([item["title"] for item in result["news"]], ["AI news"])


if __name__ == "__main__":
    unittest.main()
