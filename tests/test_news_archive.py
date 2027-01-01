import json
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

import news_archive
import news_fetcher


NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def record(title="A new AI model", link="https://news.example/story", **changes):
    item = {
        "source": "Feed",
        "title": title,
        "link": link,
        "published": NOW.isoformat(),
        "importance_score": 12,
        "status": "archived",
    }
    item.update(changes)
    return item


class NewsArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.archive_path = Path(self.temp.name) / "news_archive.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_creates_archive_and_preserves_old_records(self):
        old = record(
            "Old model release",
            "https://news.example/old",
            published=(NOW - timedelta(days=30)).isoformat(),
        )
        document = news_archive.merge_archive(
            [record(), old],
            archive_path=self.archive_path,
            now=NOW,
        )

        self.assertEqual(document["version"], 1)
        self.assertEqual(len(document["news"]), 2)
        self.assertEqual(
            {item["title"] for item in document["news"]},
            {"A new AI model", "Old model release"},
        )
        self.assertTrue(self.archive_path.exists())
        self.assertEqual(
            {item["description"] for item in document["news"]},
            {""},
        )

    def test_saves_description_and_defaults_missing_description_to_empty(self):
        described = record(
            "Described AI model",
            "https://news.example/described",
            description="A concise article summary.",
        )
        undescribed = record(
            "Undescribed AI model",
            "https://news.example/undescribed",
        )

        document = news_archive.merge_archive(
            [described, undescribed],
            archive_path=self.archive_path,
            now=NOW,
        )

        descriptions = {
            item["title"]: item["description"] for item in document["news"]
        }
        self.assertEqual(descriptions["Described AI model"], "A concise article summary.")
        self.assertEqual(descriptions["Undescribed AI model"], "")

    def test_preserves_legacy_records_without_description(self):
        legacy_record = record()
        legacy_record["archived_at"] = NOW.isoformat()
        legacy_document = {
            "version": news_archive.ARCHIVE_VERSION,
            "updated_at": NOW.isoformat(),
            "news": [legacy_record],
        }
        self.archive_path.write_text(
            json.dumps(legacy_document),
            encoding="utf-8",
        )

        document = news_archive.merge_archive(
            [
                record(
                    "New AI model",
                    "https://news.example/new",
                    description="New article summary.",
                )
            ],
            archive_path=self.archive_path,
            now=NOW + timedelta(minutes=1),
        )

        self.assertNotIn("description", document["news"][0])
        self.assertEqual(
            document["news"][1]["description"],
            "New article summary.",
        )

    def test_repeat_run_does_not_duplicate_or_overwrite_selected_status(self):
        news_archive.merge_archive(
            [record(description="Original summary.")],
            archive_path=self.archive_path,
            now=NOW,
        )
        document = news_archive.merge_archive(
            [
                record(
                    link="https://news.example/story?utm_source=feed",
                    status="daily_selected",
                    description="Updated summary.",
                )
            ],
            archive_path=self.archive_path,
            now=NOW + timedelta(hours=1),
        )

        self.assertEqual(len(document["news"]), 1)
        self.assertEqual(document["news"][0]["status"], "daily_selected")
        self.assertEqual(document["news"][0]["description"], "Original summary.")

    def test_deduplicates_by_normalized_title_and_canonical_url(self):
        document = news_archive.merge_archive(
            [
                record("OpenAI unveils a new AI model"),
                record(
                    "OpenAI unveils a new AI model!",
                    "https://news.example/story?utm_source=test",
                ),
            ],
            archive_path=self.archive_path,
            now=NOW,
        )

        self.assertEqual(len(document["news"]), 1)

    def test_chinese_title_and_old_article_are_preserved(self):
        chinese = record(
            "发布新大型语言模型",
            "https://news.example/zh/model",
            published=(NOW - timedelta(hours=73)).isoformat(),
        )
        document = news_archive.merge_archive(
            [chinese],
            archive_path=self.archive_path,
            now=NOW,
        )

        self.assertEqual(document["news"][0]["title"], "发布新大型语言模型")
        self.assertEqual(document["news"][0]["status"], "archived")

    def test_corrupted_archive_is_not_overwritten(self):
        self.archive_path.write_text("{broken", encoding="utf-8")
        before = self.archive_path.read_text(encoding="utf-8")

        with self.assertRaises(news_archive.ArchiveCorruptionError):
            news_archive.merge_archive(
                [record()],
                archive_path=self.archive_path,
                now=NOW,
            )

        self.assertEqual(
            self.archive_path.read_text(encoding="utf-8"),
            before,
        )

    def test_corrupted_archive_can_be_restored_from_backup(self):
        news_archive.merge_archive(
            [record()],
            archive_path=self.archive_path,
            now=NOW,
        )
        self.archive_path.write_text("{broken", encoding="utf-8")

        document = news_archive.merge_archive(
            [record("Second", "https://news.example/second")],
            archive_path=self.archive_path,
            now=NOW + timedelta(minutes=1),
        )

        self.assertEqual(len(document["news"]), 2)
        restored = json.loads(
            self.archive_path.read_text(encoding="utf-8")
        )
        self.assertEqual(len(restored["news"]), 2)

    def test_backup_is_created_before_atomic_update(self):
        news_archive.merge_archive(
            [record(description="Original summary.")],
            archive_path=self.archive_path,
            now=NOW,
        )
        backup_path = Path(str(self.archive_path) + ".bak")
        self.assertTrue(backup_path.exists())

        news_archive.merge_archive(
            [record("Second", "https://news.example/second")],
            archive_path=self.archive_path,
            now=NOW + timedelta(minutes=1),
        )
        backup_document = json.loads(
            backup_path.read_text(encoding="utf-8")
        )
        self.assertEqual(len(backup_document["news"]), 1)
        self.assertEqual(
            backup_document["news"][0]["description"],
            "Original summary.",
        )

    def test_invalid_records_do_not_enter_archive(self):
        invalid = [
            record(title=None),
            record(link="javascript:alert(1)"),
            record(published="not-a-date"),
        ]
        document = news_archive.merge_archive(
            invalid,
            archive_path=self.archive_path,
            now=NOW,
        )
        self.assertEqual(document["news"], [])

    def test_partial_source_failure_still_archives_working_source(self):
        news_output = Path(self.temp.name) / "news.json"
        archive_output = Path(self.temp.name) / "news_archive.json"
        sources = {
            "Unavailable": "https://unavailable.example/rss",
            "Working": "https://working.example/rss",
        }
        feed = (
            b"<rss><channel><item>"
            b"<title>OpenAI unveils a new AI model</title>"
            b"<link>https://news.example/story</link>"
            b"<pubDate>Thu, 01 Jan 2027 12:00:00 +0000</pubDate>"
            b"<description>A new AI model.</description>"
            b"</item></channel></rss>"
        )

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def read(self):
                return feed

        def open_url(request, timeout):
            if "unavailable" in request.full_url:
                raise OSError("temporary failure")
            return Response()

        with patch.object(
            news_fetcher.urllib.request,
            "urlopen",
            side_effect=open_url,
        ):
            result = news_fetcher.fetch_news(
                sources=sources,
                output_path=str(news_output),
                now=NOW,
                archive_path=str(archive_output),
            )

        document = json.loads(archive_output.read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "partial_success")
        self.assertEqual(len(document["news"]), 1)
        self.assertEqual(document["news"][0]["source"], "Working")
        self.assertEqual(document["news"][0]["description"], "A new AI model.")

    def test_archive_does_not_change_news_json_format(self):
        news_output = Path(self.temp.name) / "news.json"
        archive_output = Path(self.temp.name) / "news_archive.json"
        feed = (
            b"<rss><channel><item>"
            b"<title>OpenAI unveils a new AI model</title>"
            b"<link>https://news.example/story</link>"
            b"<pubDate>Thu, 01 Jan 2027 12:00:00 +0000</pubDate>"
            b"</item></channel></rss>"
        )

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def read(self):
                return feed

        with patch.object(
            news_fetcher.urllib.request,
            "urlopen",
            return_value=Response(),
        ):
            result = news_fetcher.fetch_news(
                sources={"Working": "https://working.example/rss"},
                output_path=str(news_output),
                now=NOW,
                archive_path=str(archive_output),
            )

        written = json.loads(news_output.read_text(encoding="utf-8"))
        self.assertEqual(set(written), {"status", "news", "errors"})
        self.assertEqual(written, result)


if __name__ == "__main__":
    unittest.main()
