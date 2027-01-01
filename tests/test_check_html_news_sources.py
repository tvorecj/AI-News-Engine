import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import check_html_news_sources as checker


class FakeHeaders(dict):
    pass


class FakeResponse:
    status = 200

    def __init__(self, body, url, content_type="text/html; charset=utf-8"):
        self.body = body
        self.url = url
        self.headers = FakeHeaders(
            {} if content_type is None else {"Content-Type": content_type}
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self, *_):
        return self.body

    def geturl(self):
        return self.url


def html_page(body):
    return body.encode("utf-8")


class HTMLExtractionTests(unittest.TestCase):
    def test_candidate_list_has_twenty_nine_entries_and_priority_subset(self):
        self.assertEqual(len(checker.CHINESE_CANDIDATES), 29)
        self.assertEqual(
            checker.PRIORITY_CANDIDATES,
            {
                "DeepSeek",
                "Moonshot AI / Kimi",
                "MiniMax",
                "ByteDance / Doubao / Seed",
                "Unitree Robotics",
                "AgiBot",
            },
        )

    def test_extracts_jsonld_newsarticle_metadata_and_canonical_url(self):
        body = html_page(
            """<html lang="en"><head>
            <link rel="canonical" href="https://deepseek.example/news/launch">
            <script type="application/ld+json">
            {"@context":"https://schema.org","@graph":[
              {"@type":"NewsArticle","headline":"New model",
               "datePublished":"2027-01-01T10:00:00Z",
               "description":"A short summary.",
               "mainEntityOfPage":{"@id":"https://deepseek.example/news/launch"}}
            ]}
            </script></head><body></body></html>"""
        )

        articles, links, language, canonical = checker.extract_articles(
            body, "https://deepseek.example/story"
        )

        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], "New model")
        self.assertEqual(articles[0]["date_published"], "2027-01-01T10:00:00Z")
        self.assertEqual(articles[0]["description"], "A short summary.")
        self.assertEqual(
            articles[0]["url"], "https://deepseek.example/news/launch"
        )
        self.assertEqual(articles[0]["language"], "en")
        self.assertEqual(language, "en")
        self.assertEqual(canonical, "https://deepseek.example/news/launch")
        self.assertEqual(links, [])

    def test_extracts_schema_article_and_html_meta_fallback(self):
        body = html_page(
            """<html lang="zh-CN"><head>
            <meta property="og:type" content="article">
            <meta property="og:title" content="发布新产品">
            <meta property="article:published_time" content="2027-01-02">
            <meta property="og:description" content="简短介绍">
            <script type="application/ld+json">
            {"@type":"https://schema.org/Article","headline":"Schema headline",
             "datePublished":"2027-01-02","description":"Schema summary",
             "url":"https://deepseek.example/news/schema"}
            </script></head><body><title>Fallback</title></body></html>"""
        )

        articles, _, language, _ = checker.extract_articles(
            body, "https://deepseek.example/news/page"
        )

        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0]["title"], "Schema headline")
        self.assertEqual(articles[0]["description"], "Schema summary")
        self.assertEqual(articles[1]["title"], "发布新产品")
        self.assertEqual(articles[1]["language"], "zh-CN")
        self.assertEqual(language, "zh-CN")

    def test_does_not_accept_http_page_without_article_date_as_news(self):
        articles, _, _, _ = checker.extract_articles(
            html_page('<html lang="en"><head><title>Company</title></head></html>'),
            "https://example.test/",
        )

        self.assertEqual(articles, [])

    def test_missing_page_language_is_unknown(self):
        articles, _, language, _ = checker.extract_articles(
            html_page("<html><head><title>Company</title></head></html>"),
            "https://example.test/",
        )

        self.assertEqual(articles, [])
        self.assertIsNone(language)

    def test_html_without_optional_attributes_does_not_raise(self):
        body = html_page(
            """<html><head><meta><meta content="orphaned value">
            <link><script type="application/ld+json">{bad json}</script></head>
            <body><a>Unlinked text</a></body></html>"""
        )

        articles, links, language, _ = checker.extract_articles(
            body, "https://example.test/"
        )

        self.assertEqual(articles, [])
        self.assertEqual(links, [])
        self.assertIsNone(language)

    def test_malformed_metadata_is_ignored(self):
        body = html_page(
            """<html><head>
            <meta property="og:type">
            <script type="application/ld+json">
            {"@type":"NewsArticle","headline":null,"datePublished":[],
             "url":{},"description":42}
            </script></head></html>"""
        )

        articles, _, _, _ = checker.extract_articles(body, "https://example.test/")

        self.assertEqual(articles, [])

    def test_mixed_valid_and_invalid_metadata_keeps_valid_article(self):
        body = html_page(
            """<html><head><script type="application/ld+json">
            {"@graph":[
              {"@type":"NewsArticle","headline":null,"datePublished":"2027-01-01"},
              {"@type":"NewsArticle","headline":"Valid story",
               "datePublished":"2027-01-01","description":null,
               "url":"https://example.test/news/valid"}
            ]}
            </script></head></html>"""
        )

        articles, _, _, _ = checker.extract_articles(body, "https://example.test/")

        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], "Valid story")
        self.assertEqual(articles[0]["description"], "")

    def test_rejects_external_article_canonical_url(self):
        body = html_page(
            """<html><script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Title","datePublished":"2027-01-01",
             "url":"https://unrelated.example/article"}
            </script></html>"""
        )

        articles, _, _, _ = checker.extract_articles(body, "https://official.test/")

        self.assertEqual(articles, [])

    def test_sitemap_extracts_loc_elements(self):
        body = html_page(
            """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://official.test/news/launch</loc></url></urlset>"""
        )

        self.assertEqual(
            checker._sitemap_urls(body, "https://official.test/sitemap.xml"),
            ["https://official.test/news/launch"],
        )


class CandidateInspectionTests(unittest.TestCase):
    def _robots_response(self, body=b"User-agent: *\nAllow: /\n"):
        return FakeResponse(
            body,
            "https://example.test/robots.txt",
            "text/plain; charset=utf-8",
        )

    def test_inspects_homepage_sitemap_and_article_without_network(self):
        article_body = html_page(
            """<html lang="en"><script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Robotics launch",
             "datePublished":"2027-01-03","description":"A robot announcement.",
             "url":"https://example.test/news/robot-launch"}
            </script></html>"""
        )
        sitemap_body = html_page(
            """<urlset><url>
            <loc>https://example.test/news/robot-launch</loc>
            </url></urlset>"""
        )
        responses = {
            "https://example.test/robots.txt": self._robots_response(),
            "https://example.test/": FakeResponse(
                html_page('<html lang="en"><a href="/news/">News</a></html>'),
                "https://example.test/",
            ),
            "https://example.test/sitemap.xml": FakeResponse(
                sitemap_body,
                "https://example.test/sitemap.xml",
                "application/xml",
            ),
            "https://example.test/news/": FakeResponse(
                html_page("<html><title>Newsroom</title></html>"),
                "https://example.test/news/",
            ),
            "https://example.test/news/robot-launch": FakeResponse(
                article_body,
                "https://example.test/news/robot-launch",
            ),
        }

        def fake_fetch(url, timeout, max_bytes):
            return_value = responses.get(url)
            if return_value is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return {
                "http_status": return_value.status,
                "final_url": return_value.geturl(),
                "content_type": return_value.headers["Content-Type"],
                "body": return_value.body,
            }

        with patch.object(checker, "fetch_url", side_effect=fake_fetch):
            result = checker.inspect_candidate(
                "Unitree Robotics",
                "https://example.test/",
                timeout=2,
                max_bytes=100_000,
            )

        self.assertEqual(result["status"], "articles_found")
        self.assertEqual(result["priority"], "high")
        self.assertEqual(len(result["articles"]), 1)
        self.assertEqual(result["articles"][0]["title"], "Robotics launch")
        self.assertEqual(result["articles"][0]["description"], "A robot announcement.")
        self.assertEqual(result["news_pages_checked"], 2)
        self.assertLessEqual(result["requests_made"], 8)

    def test_http_200_homepage_without_news_metadata_is_not_news(self):
        responses = {
            "https://example.test/robots.txt": self._robots_response(),
            "https://example.test/": FakeResponse(
                html_page("<html><title>Welcome</title></html>"),
                "https://example.test/",
            ),
            "https://example.test/sitemap.xml": FakeResponse(
                b"<urlset/>",
                "https://example.test/sitemap.xml",
                "application/xml",
            ),
        }

        with patch.object(
            checker,
            "fetch_url",
            side_effect=lambda url, *_: {
                "http_status": responses[url].status,
                "final_url": responses[url].geturl(),
                "content_type": responses[url].headers["Content-Type"],
                "body": responses[url].body,
            },
        ):
            result = checker.inspect_candidate(
                "Company",
                "https://example.test/",
                timeout=2,
                max_bytes=100_000,
            )

        self.assertEqual(result["site_http_status"], 200)
        self.assertEqual(result["status"], "no_news_pages_discovered")
        self.assertEqual(result["articles"], [])

    def test_missing_content_type_does_not_raise_and_parses_html_pages(self):
        article_body = html_page(
            """<html><script type="application/ld+json">
            {"@type":"NewsArticle","headline":"Valid story",
             "datePublished":"2027-01-01",
             "url":"https://example.test/news/story"}
            </script></html>"""
        )
        responses = {
            "https://example.test/robots.txt": FakeResponse(
                b"User-agent: *\nAllow: /\n",
                "https://example.test/robots.txt",
                "text/plain",
            ),
            "https://example.test/": FakeResponse(
                html_page('<html><meta><a href="/news/story">News</a></html>'),
                "https://example.test/",
                None,
            ),
            "https://example.test/sitemap.xml": FakeResponse(
                b"<urlset/>",
                "https://example.test/sitemap.xml",
                "application/xml",
            ),
            "https://example.test/news/story": FakeResponse(
                article_body,
                "https://example.test/news/story",
                None,
            ),
        }

        def fake_fetch(url, *_):
            response = responses[url]
            return {
                "http_status": response.status,
                "final_url": response.geturl(),
                "content_type": response.headers.get("Content-Type"),
                "body": response.body,
            }

        with patch.object(checker, "fetch_url", side_effect=fake_fetch):
            result = checker.inspect_candidate(
                "Company",
                "https://example.test/",
                timeout=2,
                max_bytes=100_000,
            )

        self.assertEqual(result["status"], "articles_found")
        self.assertEqual(result["articles"][0]["title"], "Valid story")

    def test_dns_error_is_reported_as_temporary_not_blocking(self):
        error = urllib.error.URLError(
            OSError(-5, "No address associated with hostname")
        )
        with patch.object(checker, "fetch_url", side_effect=error):
            result = checker.inspect_candidate(
                "DeepSeek",
                "https://example.test/",
                timeout=2,
                max_bytes=100_000,
            )

        self.assertEqual(result["status"], "dns_error")
        self.assertIn("DeepSeek", result["company"])
        self.assertEqual(result["articles"], [])

    def test_robots_disallow_prevents_homepage_and_sitemap_reads(self):
        with patch.object(
            checker,
            "fetch_url",
            return_value={
                "http_status": 200,
                "final_url": "https://example.test/robots.txt",
                "content_type": "text/plain",
                "body": b"User-agent: *\nDisallow: /\n",
            },
        ) as fetch:
            result = checker.inspect_candidate(
                "Company",
                "https://example.test/",
                timeout=2,
                max_bytes=100_000,
            )

        self.assertEqual(result["status"], "robots_disallowed")
        fetch.assert_called_once()


class BatchReportTests(unittest.TestCase):
    def test_batch_checks_all_candidates_with_at_most_six_workers(self):
        active = 0
        peak = 0
        lock = threading.Lock()

        def inspect(name, url, *_):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.005)
            with lock:
                active -= 1
            return {
                "company": name,
                "priority": "high" if name in checker.PRIORITY_CANDIDATES else "normal",
                "status": "manual_check",
            }

        with patch.object(checker, "inspect_candidate", side_effect=inspect):
            report = checker.build_report(timeout=1, max_bytes=1000, workers=6)

        self.assertEqual(report["candidate_count"], 29)
        self.assertEqual(len(report["results"]), 29)
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 6)

    def test_main_writes_only_the_separate_html_report(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "html-report.json"
            mocked_report = {
                "generated_at": "2027-01-01T00:00:00+00:00",
                "candidate_count": 29,
                "workers": 6,
                "timeout_seconds": 12,
                "max_response_bytes": 1_000_000,
                "max_requests_per_candidate": 8,
                "summary": {},
                "results": [],
            }
            with patch.object(checker, "build_report", return_value=mocked_report):
                result = checker.main(["--output", str(output)])

            self.assertEqual(result, 0)
            self.assertTrue(output.exists())
            self.assertFalse((Path(temporary_directory) / "news.json").exists())
            self.assertEqual(
                json.loads(output.read_text(encoding="utf-8")),
                mocked_report,
            )


if __name__ == "__main__":
    unittest.main()
