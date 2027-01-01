import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_news_selection as diagnostics
import news_fetcher


NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def valid_record(title="OpenAI unveils a new AI model", **changes):
    item = {
        "title": title,
        "link": f"https://news.example/{title.lower().replace(' ', '-')}",
        "published": NOW.isoformat(),
        "description": "A new AI model is available now.",
    }
    item.update(changes)
    return item


class AnalyzeRecordsTests(unittest.TestCase):
    def test_reports_each_validation_and_filter_rejection_reason(self):
        old_date = (NOW - timedelta(hours=73)).isoformat()
        future_date = (NOW + timedelta(seconds=1)).isoformat()
        records = [
            {"title": "", "link": "https://news.example/no-title", "published": NOW.isoformat()},
            {"title": "Missing date", "link": "https://news.example/no-date", "published": ""},
            {"title": "Missing URL", "link": None, "published": NOW.isoformat()},
            valid_record("Invalid date", published="not-a-date"),
            valid_record("Old AI model announcement", published=old_date),
            valid_record("Future AI model announcement", published=future_date),
            valid_record("Routine weather report", description="Today's local forecast."),
            valid_record("Malformed URL AI model announcement", link="https://[invalid"),
        ]

        report = diagnostics.analyze_records(
            [("Feed", records, None, "RSS")],
            now=NOW,
            news_limit=10,
            topics=[],
        )
        source = report["sources"][0]

        self.assertEqual(source["counts"]["received"], 8)
        self.assertEqual(source["counts"]["missing_title"], 1)
        self.assertEqual(source["counts"]["missing_date"], 1)
        self.assertEqual(source["counts"]["missing_url"], 1)
        self.assertEqual(source["counts"]["invalid_date"], 1)
        self.assertEqual(source["counts"]["older_than_72h"], 1)
        self.assertEqual(source["counts"]["future_date"], 1)
        self.assertEqual(source["counts"]["rejected_by_topic"], 1)
        self.assertEqual(source["counts"]["invalid_url"], 1)
        self.assertEqual(
            [record["final_status"] for record in source["records"]],
            [
                "missing_title",
                "missing_date",
                "missing_url",
                "invalid_date",
                "older_than_72h",
                "future_date",
                "rejected_by_topic",
                "invalid_url",
            ],
        )
        self.assertEqual(sum(source["final_status_counts"].values()), 8)

    def test_multiple_missing_fields_have_one_primary_final_status(self):
        report = diagnostics.analyze_records(
            [
                (
                    "Feed",
                    [{"title": None, "link": None, "published": None}],
                    None,
                    "RSS",
                )
            ],
            now=NOW,
            news_limit=3,
            topics=[],
        )
        source = report["sources"][0]

        self.assertEqual(source["counts"]["received"], 1)
        self.assertEqual(source["counts"]["missing_title"], 1)
        self.assertEqual(source["counts"]["missing_url"], 1)
        self.assertEqual(source["counts"]["missing_date"], 1)
        self.assertEqual(source["final_status_counts"], {"missing_title": 1})
        self.assertEqual(
            report["counting_model"]["final_status_counts_are_mutually_exclusive"],
            True,
        )

    def test_counts_duplicates_without_changing_original_title_or_url(self):
        first = valid_record(
            "OpenAI unveils a new AI model",
            link="https://news.example/story?utm_source=feed",
        )
        duplicate = valid_record(
            "OpenAI unveils a new AI model",
            link="https://news.example/story",
            published=(NOW - timedelta(minutes=1)).isoformat(),
        )

        report = diagnostics.analyze_records(
            [("JSON", [first, duplicate], None, "JSON Feed")],
            now=NOW,
            news_limit=3,
            topics=[],
        )
        source = report["sources"][0]

        self.assertEqual(source["counts"]["duplicates"], 1)
        self.assertEqual(source["records"][1]["final_status"], "duplicate")
        self.assertEqual(report["selected_news"][0]["title"], first["title"])
        self.assertEqual(report["selected_news"][0]["link"], first["link"])

    def test_counts_items_excluded_only_by_configured_limit(self):
        records = [
            valid_record(
                f"OpenAI unveils a new AI model {index}",
                link=f"https://news.example/{index}",
                published=(NOW - timedelta(minutes=index)).isoformat(),
            )
            for index in range(4)
        ]

        report = diagnostics.analyze_records(
            [("Atom source", records, None, "Atom")],
            now=NOW,
            news_limit=3,
            topics=[],
        )
        source = report["sources"][0]

        self.assertEqual(source["counts"]["passed_all_filters"], 4)
        self.assertEqual(source["counts"]["selected"], 3)
        self.assertEqual(source["counts"]["excluded_by_limit"], 1)
        self.assertEqual(
            sum(source["final_status_counts"].values()),
            source["counts"]["received"],
        )

    def test_invalid_title_and_html_external_url_have_explicit_statuses(self):
        report = diagnostics.analyze_records(
            [
                (
                    "HTML",
                    [
                        {
                            **valid_record(),
                            "title": 42,
                        },
                        {
                            **valid_record(),
                            "link": "https://external.example/story",
                            "_diagnostic_invalid_url": True,
                        },
                    ],
                    None,
                    "HTML",
                )
            ],
            now=NOW,
            news_limit=3,
            topics=[],
        )
        source = report["sources"][0]

        self.assertEqual(source["counts"]["invalid_title"], 1)
        self.assertEqual(source["counts"]["invalid_url"], 1)
        self.assertEqual(
            [record["final_status"] for record in source["records"]],
            ["invalid_title", "invalid_url"],
        )

    def test_report_does_not_persist_article_description(self):
        private_article_text = "FULL ARTICLE BODY " + ("long text " * 100)
        report = diagnostics.analyze_records(
            [
                (
                    "Feed",
                    [valid_record(description=private_article_text)],
                    None,
                    "RSS",
                )
            ],
            now=NOW,
            news_limit=3,
            topics=[],
        )
        serialized = json.dumps(report, ensure_ascii=False)

        self.assertNotIn(private_article_text, serialized)
        self.assertNotIn("description", report["sources"][0]["records"][0])

    def test_source_error_is_reported_without_losing_other_sources(self):
        report = diagnostics.analyze_records(
            [
                ("Unavailable", None, "HTTPError: 403", "RSS"),
                ("Working", [valid_record()], None, "HTML"),
            ],
            now=NOW,
            news_limit=3,
            topics=[],
        )

        self.assertEqual(report["sources"][0]["error"], "HTTPError: 403")
        self.assertEqual(report["sources"][0]["counts"]["received"], 0)
        self.assertEqual(report["sources"][1]["counts"]["selected"], 1)
        self.assertEqual(report["format_totals"]["HTML"]["selected"], 1)

    def test_json_feed_diagnostic_parse_retains_invalid_records(self):
        body = json.dumps(
            {
                "version": "https://jsonfeed.org/version/1.1",
                "items": [
                    {"title": None, "url": "https://news.example/missing-title"},
                    {"title": "Good", "url": "https://news.example/good",
                     "date_published": NOW.isoformat()},
                ],
            }
        ).encode()

        parsed = news_fetcher._parse_feed_items(
            body, include_invalid_json=True
        )

        self.assertEqual(len(parsed), 2)
        self.assertIsNone(parsed[0]["title"])
        self.assertEqual(parsed[0]["link"], "https://news.example/missing-title")
        self.assertEqual(len(news_fetcher._parse_feed_items(body)), 1)


class DiagnosticRunnerTests(unittest.TestCase):
    def test_build_report_uses_at_most_six_parallel_source_fetches(self):
        active = 0
        peak = 0
        lock = threading.Lock()

        def fake_fetch(source):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.005)
            with lock:
                active -= 1
            return source[0], [], None, "RSS"

        sources = {
            f"Feed {index}": f"https://feed{index}.example/rss"
            for index in range(10)
        }
        with patch.object(
            news_fetcher, "_fetch_source_diagnostic", side_effect=fake_fetch
        ):
            report = diagnostics.build_report(sources, now=NOW, workers=6)

        self.assertEqual(report["source_count"], 10)
        self.assertEqual(report["workers"], 6)
        self.assertLessEqual(peak, 6)

    def test_default_batch_contains_all_twenty_six_sources_and_formats(self):
        def fake_fetch(source):
            name, _ = source
            source_format = (
                "HTML" if name in news_fetcher.HTML_SOURCES else "RSS"
            )
            return name, [], None, source_format

        with patch.object(
            news_fetcher, "_fetch_source_diagnostic", side_effect=fake_fetch
        ):
            report = diagnostics.build_report(now=NOW)

        self.assertEqual(report["source_count"], 26)
        self.assertEqual(report["format_totals"]["HTML"]["received"], 0)
        self.assertEqual(report["format_totals"]["RSS"]["received"], 0)
        self.assertLessEqual(report["workers"], 6)

    def test_fetch_diagnostics_identify_rss_atom_json_and_html(self):
        class FakeResponse:
            status = 200

            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def read(self):
                return self.body

        payloads = {
            "https://feed.example/rss": b"<rss><channel><item/></channel></rss>",
            "https://feed.example/atom": (
                b'<feed xmlns="http://www.w3.org/2005/Atom"><entry/></feed>'
            ),
            "https://feed.example/json": json.dumps(
                {
                    "version": "https://jsonfeed.org/version/1",
                    "items": [],
                }
            ).encode(),
        }

        with patch.object(
            news_fetcher.urllib.request,
            "urlopen",
            side_effect=lambda request, timeout: FakeResponse(
                payloads[request.full_url]
            ),
        ):
            rss = news_fetcher._fetch_source_diagnostic(
                ("RSS", "https://feed.example/rss")
            )
            atom = news_fetcher._fetch_source_diagnostic(
                ("Atom", "https://feed.example/atom")
            )
            json_feed = news_fetcher._fetch_source_diagnostic(
                ("JSON", "https://feed.example/json")
            )

        with patch.object(
            news_fetcher.html_news_sources,
            "fetch_html_source",
            return_value=([], None),
        ):
            html_source = news_fetcher._fetch_source_diagnostic(
                ("DeepSeek", news_fetcher.HTML_SOURCES["DeepSeek"])
            )

        self.assertEqual(
            [rss[3], atom[3], json_feed[3], html_source[3]],
            ["RSS", "Atom", "JSON Feed", "HTML"],
        )

    def test_main_writes_separate_report_and_does_not_write_news_json(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "diagnostics.json"
            mocked_report = {
                "source_count": 0,
                "selected_news": [],
                "sources": [],
                "format_totals": {},
                "generated_at": NOW.isoformat(),
                "max_age_hours": 72,
                "news_limit": 3,
                "workers": 1,
            }
            with patch.object(
                diagnostics, "build_report", return_value=mocked_report
            ):
                result = diagnostics.main(["--output", str(output)])

            self.assertEqual(result, 0)
            self.assertEqual(
                json.loads(output.read_text(encoding="utf-8")),
                mocked_report,
            )
            self.assertFalse((Path(directory) / "news.json").exists())


if __name__ == "__main__":
    unittest.main()
