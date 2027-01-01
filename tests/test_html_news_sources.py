import unittest
from unittest.mock import patch

import html_news_sources


def html_bytes(body):
    return body.encode("utf-8")


class HTMLExtractionTests(unittest.TestCase):
    def test_extracts_jsonld_article_and_chinese_metadata(self):
        body = html_bytes(
            """<html lang="zh-CN"><head>
            <link rel="canonical" href="https://www.deepseek.com/news/model">
            <script type="application/ld+json">
            {"@type":"NewsArticle","headline":"发布新大型语言模型",
             "datePublished":"2027-01-01T10:00:00+08:00",
             "description":"人工智能模型突破",
             "url":"https://www.deepseek.com/news/model"}
            </script></head></html>"""
        )

        items, links, language = html_news_sources.extract_html_items(
            body, "https://www.deepseek.com/"
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "发布新大型语言模型")
        self.assertEqual(
            items[0]["link"], "https://www.deepseek.com/news/model"
        )
        self.assertEqual(items[0]["description"], "人工智能模型突破")
        self.assertEqual(language, "zh-CN")
        self.assertEqual(links, [])

    def test_malformed_neighbor_metadata_does_not_hide_valid_article(self):
        body = html_bytes(
            """<html><head><script type="application/ld+json">
            {"@graph":[
              {"@type":"NewsArticle","headline":null,"datePublished":[]},
              {"@type":"Article","headline":"MiniMax 发布新模型",
               "datePublished":"2027-01-01","url":"https://www.minimax.io/news/model"}
            ]}
            </script></head></html>"""
        )

        items, _, _ = html_news_sources.extract_html_items(
            body, "https://www.minimax.io/"
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "MiniMax 发布新模型")

    def test_missing_language_content_type_and_attributes_are_safe(self):
        body = html_bytes(
            "<html><head><meta><link><script></script></head>"
            "<body><a>news</a></body></html>"
        )

        items, links, language = html_news_sources.extract_html_items(
            body, "https://www.sensetime.com/en"
        )

        self.assertEqual(items, [])
        self.assertEqual(links, [])
        self.assertIsNone(language)


class HTMLSafetyTests(unittest.TestCase):
    def test_safe_url_rejects_external_javascript_and_external_domain(self):
        self.assertIsNone(
            html_news_sources._safe_url(
                "javascript:alert(1)", "https://www.deepseek.com/"
            )
        )
        self.assertIsNone(
            html_news_sources._safe_url(
                "https://unrelated.example/news/model",
                "https://www.deepseek.com/",
            )
        )
        self.assertEqual(
            html_news_sources._safe_url(
                "/news/model", "https://www.deepseek.com/"
            ),
            "https://www.deepseek.com/news/model",
        )

    def test_redirect_to_external_domain_is_rejected(self):
        def fake_fetch(url, timeout, max_bytes):
            del timeout, max_bytes
            if url.endswith("/robots.txt"):
                return {
                    "status": 200,
                    "final_url": url,
                    "content_type": "text/plain",
                    "body": b"User-agent: *\nAllow: /\n",
                }
            return {
                "status": 200,
                "final_url": "https://news.example/outside",
                "content_type": "text/html",
                "body": b"<html></html>",
            }

        with patch.object(html_news_sources, "_fetch_url", side_effect=fake_fetch):
            items, error = html_news_sources.fetch_html_source(
                "DeepSeek", "https://www.deepseek.com/"
            )

        self.assertIsNone(items)
        self.assertIn("outside approved domain", error)

    def test_robots_disallow_is_reported_without_fetching_homepage(self):
        def fake_fetch(url, timeout, max_bytes):
            del timeout, max_bytes
            return {
                "status": 200,
                "final_url": url,
                "content_type": "text/plain",
                "body": b"User-agent: *\nDisallow: /\n",
            }

        with patch.object(html_news_sources, "_fetch_url", side_effect=fake_fetch) as fetch:
            items, error = html_news_sources.fetch_html_source(
                "MiniMax", "https://www.minimax.io/"
            )

        self.assertIsNone(items)
        self.assertIn("robots.txt disallows", error)
        fetch.assert_called_once()

    def test_http_200_without_article_metadata_is_not_a_successful_item(self):
        items, _, _ = html_news_sources.extract_html_items(
            html_bytes("<html lang=\"en\"><head><title>Company</title></head></html>"),
            "https://www.sensetime.com/en",
        )

        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
