import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import news_script_generator as generator


ARTICLE = (
    "Researchers announced a new AI model on Tuesday. "
    "The article says it is available to developers."
)


def valid_model_script():
    sections = [
        {
            "id": section_id,
            "narration": (
                f"У цій частині розповідаємо про новину та її контекст. "
                f"{'Це лише пояснення фактів із джерела. ' * 10}"
            ),
            "evidence_quotes": ["Researchers announced a new AI model on Tuesday."],
        }
        for section_id in generator.SECTION_IDS
    ]
    return {
        "sections": sections,
        "visual_plan": [
            {
                "scene": index,
                "description": "Оригінальна AI-візуалізація технологічної теми.",
                "asset_type": "original_ai_generated",
            }
            for index in range(1, 4)
        ],
    }


class ArticleTextTests(unittest.TestCase):
    def test_extracts_paragraphs_and_ignores_navigation_and_scripts(self):
        document = (
            "<html><nav><p>Navigation text</p></nav>"
            "<article><p>First &amp; useful paragraph.</p>"
            "<script><p>Not article text</p></script>"
            "<p>Second paragraph.</p></article></html>"
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "First & useful paragraph.\nSecond paragraph.",
        )

    def test_rejects_pages_without_article_paragraphs(self):
        with self.assertRaisesRegex(ValueError, "readable article paragraphs"):
            generator.extract_article_text("<html><div>Only a headline</div></html>")


class ScriptValidationTests(unittest.TestCase):
    def test_accepts_grounded_script_and_builds_voiceover(self):
        script = valid_model_script()

        voiceover, words = generator._validate_script(script, ARTICLE)

        self.assertGreaterEqual(words, generator.MIN_SCRIPT_WORDS)
        self.assertEqual(len(voiceover.split("\n\n")), len(generator.SECTION_IDS))

    def test_rejects_evidence_not_present_in_article(self):
        script = valid_model_script()
        script["sections"][1]["evidence_quotes"] = ["A claim absent from the source"]

        with self.assertRaisesRegex(ValueError, "not found in the article"):
            generator._validate_script(script, ARTICLE)

    def test_rejects_unlicensed_source_media_suggestions(self):
        script = valid_model_script()
        script["visual_plan"][0]["asset_type"] = "source_article_image"

        with self.assertRaisesRegex(ValueError, "original AI-generated visual"):
            generator._validate_script(script, ARTICLE)

    def test_rejects_voiceover_outside_two_to_five_minute_range(self):
        script = valid_model_script()
        for section in script["sections"]:
            section["narration"] = "Короткий текст."

        with self.assertRaisesRegex(ValueError, "must contain"):
            generator._validate_script(script, ARTICLE)

    def test_generate_script_parses_model_response_and_estimates_duration(self):
        response_body = {
            "choices": [
                {"message": {"content": json.dumps(valid_model_script(), ensure_ascii=False)}}
            ]
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(response_body).encode("utf-8")

        with patch.object(generator.urllib.request, "urlopen", return_value=response):
            script = generator.generate_script(
                {
                    "title": "New AI model announced",
                    "source": "Example News",
                    "published": "2026-12-23T00:00:00Z",
                    "link": "https://example.test/article",
                },
                ARTICLE,
                "test-key",
            )

        self.assertEqual(script["language"], "uk")
        self.assertGreaterEqual(script["duration_seconds"], 120)
        self.assertLessEqual(script["duration_seconds"], 300)
        self.assertEqual(len(script["sections"]), len(generator.SECTION_IDS))


class GenerateScriptsTests(unittest.TestCase):
    def test_generates_json_files_in_ranked_story_order(self):
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "news.json"
            output_dir = Path(temp_dir) / "scripts"
            input_path.write_text(
                json.dumps({"status": "success", "news": [story]}, ensure_ascii=False),
                encoding="utf-8",
            )
            with (
                patch.object(generator, "fetch_article_text", return_value=ARTICLE),
                patch.object(generator, "generate_script", return_value={"language": "uk"}),
            ):
                paths = generator.generate_scripts(input_path, output_dir, "test-key")

            self.assertEqual(paths[0].name, "01-new-ai-model-announced.json")
            self.assertEqual(json.loads(paths[0].read_text(encoding="utf-8")), {"language": "uk"})


if __name__ == "__main__":
    unittest.main()
