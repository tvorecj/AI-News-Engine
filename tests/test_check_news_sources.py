import json
import tempfile
import threading
import time
import unittest
import urllib.error
import sys
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import check_news_sources as checker


class FakeHeaders(dict):
    def get_content_charset(self):
        return "utf-8"


class FakeResponse:
    status = 200

    def __init__(self, body, url="https://example.test/feed", content_type=""):
        self.body = body
        self.url = url
        self.headers = FakeHeaders({"Content-Type": content_type})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self, *_):
        return self.body

    def geturl(self):
        return self.url


def rss_feed():
    return (
        b"<rss><channel>"
        b"<item><title>Title</title><link>https://example.test/story</link>"
        b"<pubDate>Thu, 01 Jan 2026 00:00:00 GMT</pubDate></item>"
        b"</channel></rss>"
    )


def atom_feed():
    return (
        b'<feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><title>Title</title>"
        b'<link href="https://example.test/story"/>'
        b"<updated>2026-01-01T00:00:00Z</updated></entry>"
        b"</feed>"
    )


class FeedParsingTests(unittest.TestCase):
    def test_candidate_list_contains_twenty_nine_entries(self):
        self.assertEqual(len(checker.CHINESE_CANDIDATES), 29)

    def test_existing_sources_and_candidate_sources_are_distinct(self):
        overlap = set(checker.news_fetcher.SOURCES).intersection(
            checker.CHINESE_CANDIDATES
        )
        self.assertEqual(overlap, {"Alibaba Qwen"})

    def test_parses_rss_feed_and_complete_fields(self):
        parsed = checker.parse_feed(rss_feed())

        self.assertEqual(parsed[0], "RSS")
        self.assertEqual(parsed[1], 1)
        self.assertEqual(parsed[2], 1)

    def test_parses_atom_feed_and_complete_fields(self):
        parsed = checker.parse_feed(atom_feed())

        self.assertEqual(parsed[0], "Atom")
        self.assertEqual(parsed[1], 1)
        self.assertEqual(parsed[2], 1)

    def test_parses_json_feed_and_complete_fields(self):
        body = json.dumps(
            {
                "version": "https://jsonfeed.org/version/1.1",
                "items": [
                    {
                        "title": "Title",
                        "url": "https://example.test/story",
                        "date_published": "2026-01-01T00:00:00Z",
                    }
                ],
            }
        ).encode("utf-8")

        parsed = checker.parse_feed(body)

        self.assertEqual(parsed, ("JSON", 1, 1))

    def test_http_200_html_is_not_classified_as_feed(self):
        body = b"<!doctype html><html lang=\"en\"><title>News</title></html>"
        with patch.object(
            checker.urllib.request,
            "urlopen",
            return_value=FakeResponse(body, content_type="text/html"),
        ):
            result = checker.inspect_source(
                "HTML source",
                "https://example.test/",
                timeout=5,
                max_bytes=100_000,
                discover=False,
            )

        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["format"], "HTML")
        self.assertEqual(result["category"], "website_no_feed")

    def test_dns_error_is_not_invalid_address(self):
        error = urllib.error.URLError(
            OSError(-5, "No address associated with hostname")
        )
        with patch.object(checker.urllib.request, "urlopen", side_effect=error):
            result = checker.inspect_source(
                "DNS source",
                "https://missing.example/",
                timeout=5,
                max_bytes=100_000,
            )

        self.assertEqual(result["category"], "dns_error")
        self.assertEqual(result["recommendation"], "manual_check")

    def test_http_404_is_invalid_address(self):
        error = urllib.error.HTTPError(
            "https://example.test/missing",
            404,
            "Not Found",
            {},
            None,
        )
        with patch.object(checker.urllib.request, "urlopen", side_effect=error):
            result = checker.inspect_source(
                "Missing source",
                "https://example.test/missing",
                timeout=5,
                max_bytes=100_000,
            )

        self.assertEqual(result["category"], "invalid_address")
        self.assertEqual(result["http_status"], 404)

    def test_html_feed_link_is_discovered(self):
        body = (
            b'<html lang="en"><a href="/news/rss.xml">RSS</a></html>'
        )
        responses = {
            "https://example.test/": FakeResponse(
                body,
                url="https://example.test/",
                content_type="text/html",
            ),
            "https://example.test/news/rss.xml": FakeResponse(
                rss_feed(),
                url="https://example.test/news/rss.xml",
                content_type="application/rss+xml",
            ),
            "https://example.test/sitemap.xml": FakeResponse(
                b"<urlset/>",
                url="https://example.test/sitemap.xml",
                content_type="application/xml",
            ),
        }

        def open_url(request, timeout):
            return responses[request.full_url]

        with patch.object(checker.urllib.request, "urlopen", side_effect=open_url):
            result = checker.inspect_source(
                "Candidate",
                "https://example.test/",
                timeout=5,
                max_bytes=100_000,
                discover=True,
            )

        self.assertEqual(result["category"], "working_feed")
        self.assertEqual(result["format"], "RSS")
        self.assertEqual(result["feed_url"], "https://example.test/news/rss.xml")

    def test_sitemap_locations_are_discovered(self):
        body = (
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://example.test/news/rss.xml</loc></url>"
            b"</urlset>"
        )

        links = checker.discover_sitemap_links(
            "https://example.test/sitemap.xml", body
        )

        self.assertEqual(
            links, ["https://example.test/news/rss.xml"]
        )


class ReportAndConcurrencyTests(unittest.TestCase):
    def test_report_contains_existing_and_candidate_counts(self):
        with patch.object(checker, "inspect_source", return_value={
            "name": "Test",
            "category": "temporary_error",
            "recommendation": "manual_check",
        }):
            report = checker.build_report(timeout=2, max_bytes=100_000, workers=6)

        self.assertEqual(report["existing_source_count"], 23)
        self.assertEqual(report["candidate_source_count"], 29)
        self.assertEqual(report["source_count"], 52)
        self.assertLessEqual(report["workers"], 6)

    def test_parallel_check_never_exceeds_six_workers(self):
        active = 0
        peak = 0
        lock = threading.Lock()

        def inspect(*_):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return {
                "name": "Test",
                "category": "temporary_error",
                "recommendation": "manual_check",
            }

        with patch.object(checker, "inspect_source", side_effect=inspect):
            report = checker.build_report(timeout=2, max_bytes=100_000, workers=6)

        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 6)

    def test_main_writes_separate_report_not_news_json(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "report.json"
            with patch.object(
                checker,
                "build_report",
                return_value={
                    "source_count": 0,
                    "existing_source_count": 23,
                    "candidate_source_count": 29,
                    "workers": 6,
                    "timeout_seconds": 15,
                    "max_response_bytes": 2_000_000,
                    "summary": {
                        "working_feeds": [],
                        "websites_without_feeds": [],
                        "dns_errors": [],
                        "temporary_errors": [],
                        "invalid_addresses": [],
                        "manual_checks": [],
                    },
                    "results": [],
                },
            ):
                exit_code = checker.main(["--output", str(output)])

            self.assertEqual(exit_code, 0)
            self.assertTrue(output.exists())
            self.assertFalse((output.parent / "news.json").exists())
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["existing_source_count"], 23)
            self.assertEqual(report["candidate_source_count"], 29)


if __name__ == "__main__":
    unittest.main()
