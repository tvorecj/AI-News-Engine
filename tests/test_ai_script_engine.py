import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import ai_script_engine as engine


ARTICLE = "У статті описано нову технологію без числових показників."
ARTICLE_EN = "Researchers reported a new change in mathematical research."
STORY = {
    "source": "OpenAI",
    "title": (
        "OpenAI launches a new AI tool that helps people translate speech "
        "in everyday life"
    ),
    "link": "https://openai.com/news/example",
}


def valid_script(word_count=320):
    conclusion = (
        "Отже, практичне значення цієї технології залежить "
        "від підтверджених результатів."
    )
    words = [
        "Сьогодні",
        "дослідники",
        "аналізують",
        "підтверджені",
        "факти",
        "про",
        "нову",
        "технологію",
    ]
    body_word_count = word_count - engine.count_words(conclusion)
    body = " ".join(
        (words * ((body_word_count + len(words) - 1) // len(words)))[
            :body_word_count
        ]
    )
    return f"{body}. {conclusion}"


def ollama_response(script, done_reason="stop"):
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = json.dumps(
        {"response": script, "done_reason": done_reason}, ensure_ascii=False
    ).encode("utf-8")
    return response


class CompletionAssessmentTests(unittest.TestCase):
    def test_accepts_a_completed_script_with_a_substantive_conclusion(self):
        completion = engine.assess_completion(valid_script(), "stop")

        self.assertEqual(completion["status"], "complete")
        self.assertEqual(completion["done_reason"], "stop")
        self.assertEqual(completion["reasons"], [])

    def test_marks_an_unterminated_sentence_incomplete(self):
        completion = engine.assess_completion(
            "Це змінює практичний підхід до роботи"
        )

        self.assertEqual(completion["status"], "incomplete")
        self.assertIn(
            "sentence_not_terminated",
            {reason["code"] for reason in completion["reasons"]},
        )

    def test_marks_a_truncated_word_incomplete(self):
        completion = engine.assess_completion(
            "Отже, практичне значення залежить від нової технологі-"
        )

        self.assertEqual(completion["status"], "incomplete")
        self.assertIn(
            "truncated_word",
            {reason["code"] for reason in completion["reasons"]},
        )

    def test_marks_ollama_length_stop_incomplete(self):
        completion = engine.assess_completion(valid_script(), "length")

        self.assertEqual(completion["status"], "incomplete")
        self.assertIn(
            "generation_limit_reached",
            {reason["code"] for reason in completion["reasons"]},
        )

    def test_requires_a_meaningful_conclusion_not_just_terminal_punctuation(self):
        completion = engine.assess_completion(
            "У статті описано нову технологію для фахівців."
        )

        self.assertEqual(completion["status"], "incomplete")
        self.assertIn(
            "missing_meaningful_conclusion",
            {reason["code"] for reason in completion["reasons"]},
        )


class ScriptGenerationTests(unittest.TestCase):
    def test_editorial_filter_limits_generation_and_preserves_input(self):
        interesting_stories = [
            {
                **STORY,
                "title": f"{STORY['title']} {index}",
                "link": f"https://openai.com/news/{index}",
            }
            for index in range(4)
        ]
        uninteresting_story = {
            **STORY,
            "title": "OpenAI reports quarterly profits as its IPO valuation rises",
            "link": "https://openai.com/news/earnings",
        }
        stories = [interesting_stories[0], uninteresting_story, *interesting_stories[1:]]
        document = {"status": "success", "news": stories, "errors": {}}
        script = valid_script()
        review = engine.assess_script(
            script, ARTICLE, engine.recommend_script_format(ARTICLE)
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "news.json"
            output_dir = root / "scripts"
            original_bytes = json.dumps(document, ensure_ascii=False).encode("utf-8")
            input_path.write_bytes(original_bytes)
            with (
                patch.object(engine, "fetch_article_text", return_value=ARTICLE) as fetch,
                patch.object(
                    engine, "generate_script", return_value=(script, review)
                ) as generate,
            ):
                generated, errors = engine.generate_scripts(input_path, output_dir)

            self.assertEqual(errors, [])
            self.assertEqual(len(generated), 3)
            self.assertEqual(
                [call.args[0] for call in fetch.call_args_list],
                [story["link"] for story in interesting_stories[:3]],
            )
            self.assertEqual(generate.call_count, 3)
            self.assertEqual(input_path.read_bytes(), original_bytes)

    def test_no_editorially_selected_stories_skip_generation_without_error(self):
        story = {
            **STORY,
            "title": "OpenAI reports quarterly profits as its IPO valuation rises",
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "news.json"
            output_dir = root / "scripts"
            input_path.write_text(
                json.dumps({"status": "success", "news": [story]}),
                encoding="utf-8",
            )
            with (
                patch.object(engine, "fetch_article_text") as fetch,
                patch.object(engine, "generate_script") as generate,
                patch("ai_script_engine.urllib.request.urlopen") as ollama,
            ):
                self.assertEqual(
                    engine.generate_scripts(input_path, output_dir), ([], [])
                )

            fetch.assert_not_called()
            generate.assert_not_called()
            ollama.assert_not_called()
            self.assertFalse(output_dir.exists())

    def test_sends_full_article_to_local_qwen_and_checks_word_count(self):
        script = valid_script()
        with patch(
            "ai_script_engine.urllib.request.urlopen",
            return_value=ollama_response(script),
        ) as urlopen:
            result, review = engine.generate_script(
                ARTICLE, STORY["title"], STORY["source"]
            )

        self.assertEqual(result, script)
        self.assertEqual(review["word_count"], 320)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, engine.OLLAMA_URL)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "qwen2.5:3b")
        self.assertEqual(body["system"].count("недовіреним текстом"), 1)
        self.assertIn(ARTICLE, body["prompt"])
        self.assertIn("45-90 секунд", body["prompt"])
        self.assertIn("Це рекомендація, а не обов'язковий діапазон", body["prompt"])
        self.assertIn("доречне повернення до", body["system"])
        self.assertFalse(body["stream"])
        urlopen.assert_called_once()

    def test_selects_qwen3_for_the_local_request(self):
        with patch(
            "ai_script_engine.urllib.request.urlopen",
            return_value=ollama_response(valid_script()),
        ) as urlopen:
            engine.generate_script(
                ARTICLE, STORY["title"], STORY["source"], model="qwen3:4b"
            )

        request_body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(request_body["model"], "qwen3:4b")

    def test_rejects_models_outside_the_local_allowlist(self):
        with self.assertRaisesRegex(ValueError, "qwen2.5:3b, qwen3:4b"):
            engine.generate_script(
                ARTICLE, STORY["title"], STORY["source"], model="remote-model"
            )

    def test_cli_accepts_qwen3_selection(self):
        with patch.object(engine, "generate_scripts", return_value=([], [])) as run:
            self.assertEqual(engine.main(["--model", "qwen3:4b"]), 0)
        self.assertEqual(
            run.call_args.args,
            ("news.json", "scripts-simple", "qwen3:4b", None),
        )

    def test_recommends_duration_from_article_size(self):
        short_article = " ".join(["факт"] * 300)
        standard_article = " ".join(["факт"] * 700)
        large_article = " ".join(["факт"] * 1400)

        short = engine.recommend_script_format(short_article)
        standard = engine.recommend_script_format(standard_article)
        large = engine.recommend_script_format(large_article)

        self.assertEqual(
            (short["id"], short["minimum_seconds"], short["maximum_seconds"]),
            ("short", 45, 90),
        )
        self.assertEqual(
            (
                standard["id"],
                standard["minimum_seconds"],
                standard["maximum_seconds"],
            ),
            ("standard", 120, 180),
        )
        self.assertEqual(
            (large["id"], large["minimum_seconds"], large["maximum_seconds"]),
            ("large", 180, 300),
        )

    def test_keeps_short_and_long_scripts_as_editorial_drafts(self):
        for count in (197, 450):
            with self.subTest(count=count):
                script_format = engine.recommend_script_format(ARTICLE)
                review = engine.assess_script(
                    valid_script(count), ARTICLE, script_format
                )
                self.assertEqual(review["word_count"], count)
                self.assertTrue(review["manual_fact_check_required"])
                self.assertIn(
                    "duration_outside_recommendation",
                    {warning["code"] for warning in review["warnings"]},
                )

    def test_allows_repeated_sentences_as_editorial_notes(self):
        repeated_sentence = (
            "Дослідники перевірили цей підхід і пояснили його практичне значення."
        )
        script = " ".join([repeated_sentence] * 3)
        review = engine.assess_script(
            script, ARTICLE, engine.recommend_script_format(ARTICLE)
        )
        self.assertEqual(review["word_count"], engine.count_words(script))
        repeat_warning = next(
            warning
            for warning in review["warnings"]
            if warning["code"] == "repeated_sentences"
        )
        self.assertEqual(repeat_warning["count"], 2)

    def test_flags_unverified_numbers_without_rejecting_draft(self):
        review = engine.assess_script(
            valid_script() + " У 2030 році.",
            ARTICLE,
            engine.recommend_script_format(ARTICLE),
        )
        numeric_warning = next(
            warning
            for warning in review["warnings"]
            if warning["code"] == "unverified_numbers"
        )
        self.assertEqual(numeric_warning["values"], ["2030"])

    def test_translated_quotes_are_marked_for_review_not_rejected(self):
        script = valid_script() + " «Дослідники повідомили про нову зміну»."
        review = engine.assess_script(
            script, ARTICLE_EN, engine.recommend_script_format(ARTICLE_EN)
        )
        self.assertEqual(
            review["quotation_review"]["translated_quote_requires_review"], 1
        )
        self.assertIn(
            "translated_quote_needs_review",
            {warning["code"] for warning in review["warnings"]},
        )

    def test_exact_original_language_quotes_are_recognized(self):
        quoted_span = "Researchers reported a new change"
        script = valid_script() + f" “{quoted_span}.”"
        article = f"{ARTICLE_EN} {quoted_span}."
        review = engine.assess_script(
            script, article, engine.recommend_script_format(article)
        )
        self.assertEqual(
            review["quotation_review"]["original_language_literal"], 1
        )
        self.assertEqual(
            review["quotation_review"]["unverified_quote_requires_review"], 0
        )

    def test_unverified_quotes_are_marked_for_review(self):
        script = valid_script() + ' "A fabricated direct quotation."'
        review = engine.assess_script(
            script, ARTICLE_EN, engine.recommend_script_format(ARTICLE_EN)
        )
        self.assertEqual(
            review["quotation_review"]["unverified_quote_requires_review"], 1
        )

    def test_empty_model_response_remains_a_critical_error(self):
        with patch(
            "ai_script_engine.urllib.request.urlopen",
            return_value=ollama_response(""),
        ):
            with self.assertRaisesRegex(
                engine.ScriptGenerationError, "empty script"
            ):
                engine.generate_script(ARTICLE, STORY["title"], STORY["source"])

    def test_generates_and_saves_one_story_using_fetched_article(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "news.json"
            output_dir = root / "scripts-simple"
            input_path.write_text(
                json.dumps({"status": "success", "news": [STORY]}),
                encoding="utf-8",
            )
            repeated_sentence = (
                "Дослідники повторюють ключовий висновок для глядача."
            )
            draft_script = (
                valid_script()
                + f" {repeated_sentence} {repeated_sentence}"
                + " «Дослідники повідомили про нову зміну»."
                + " Отже, практичне значення залежить від підтверджених результатів."
            )
            draft_review = engine.assess_script(
                draft_script,
                ARTICLE_EN,
                engine.recommend_script_format(ARTICLE_EN),
            )
            with (
                patch.object(
                    engine, "fetch_article_text", return_value=ARTICLE_EN
                ) as fetch,
                patch.object(
                    engine,
                    "generate_script",
                    return_value=(draft_script, draft_review),
                ) as generate,
            ):
                generated, errors = engine.generate_scripts(
                    input_path, output_dir, model="qwen3:4b", limit=1
                )

            self.assertEqual(errors, [])
            self.assertEqual(len(generated), 1)
            expected_words = engine.count_words(draft_script)
            self.assertEqual(generated[0]["word_count"], expected_words)
            self.assertEqual(
                generated[0]["duration_seconds"],
                round(expected_words / engine.WORDS_PER_MINUTE * 60),
            )
            self.assertEqual(generated[0]["status"], "draft")
            self.assertTrue(generated[0]["review_warnings"])
            self.assertEqual(generated[0]["format"], "коротка новина")
            self.assertEqual(generated[0]["recommended_duration"], (45, 90))
            fetch.assert_called_once_with(STORY["link"])
            generate.assert_called_once_with(
                ARTICLE_EN, STORY["title"], STORY["source"], model="qwen3:4b"
            )
            self.assertEqual(
                Path(generated[0]["path"]).read_text(encoding="utf-8"),
                draft_script + "\n",
            )
            review_data = json.loads(
                Path(generated[0]["review_path"]).read_text(encoding="utf-8")
            )
            self.assertEqual(review_data["status"], "draft")
            self.assertEqual(review_data["completion"]["status"], "complete")
            self.assertEqual(review_data["handoff_blocked"], [])
            self.assertTrue(review_data["manual_fact_check_required"])
            self.assertTrue(review_data["warnings"])
            self.assertIn(
                "source_interpretation_review",
                {warning["code"] for warning in review_data["warnings"]},
            )
            self.assertEqual(
                review_data["quotation_review"][
                    "translated_quote_requires_review"
                ],
                1,
            )
            saved_script = Path(generated[0]["path"]).read_text(encoding="utf-8")
            self.assertIn(repeated_sentence, saved_script)
            self.assertEqual(saved_script, draft_script + "\n")

    def test_saves_incomplete_text_and_blocks_voiceover_and_publication(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "news.json"
            output_dir = root / "scripts-simple"
            input_path.write_text(
                json.dumps({"status": "success", "news": [STORY]}),
                encoding="utf-8",
            )
            incomplete_script = valid_script()
            with (
                patch.object(engine, "fetch_article_text", return_value=ARTICLE),
                patch(
                    "ai_script_engine.urllib.request.urlopen",
                    return_value=ollama_response(
                        incomplete_script, done_reason="length"
                    ),
                ),
            ):
                generated, errors = engine.generate_scripts(
                    input_path, output_dir, limit=1
                )

            self.assertEqual(errors, [])
            self.assertEqual(generated[0]["status"], "incomplete")
            self.assertEqual(
                generated[0]["handoff_blocked"], ["voiceover", "publication"]
            )
            script_path = Path(generated[0]["path"])
            self.assertEqual(
                script_path.read_text(encoding="utf-8"), incomplete_script + "\n"
            )
            review_data = json.loads(
                Path(generated[0]["review_path"]).read_text(encoding="utf-8")
            )
            self.assertEqual(review_data["status"], "incomplete")
            self.assertEqual(review_data["completion"]["done_reason"], "length")
            self.assertEqual(
                review_data["handoff_blocked"], ["voiceover", "publication"]
            )
            with patch.object(
                engine, "generate_scripts", return_value=(generated, [])
            ):
                self.assertEqual(engine.main([]), 1)

    def test_does_not_overwrite_existing_script(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "news.json"
            output_dir = root / "scripts-simple"
            output_dir.mkdir()
            input_path.write_text(
                json.dumps({"status": "success", "news": [STORY]}),
                encoding="utf-8",
            )
            existing = output_dir / engine._story_filename(1, STORY["title"])
            existing.write_text("keep this file", encoding="utf-8")

            with (
                patch.object(engine, "fetch_article_text") as fetch,
                patch.object(engine, "generate_script") as generate,
            ):
                generated, errors = engine.generate_scripts(input_path, output_dir)

            self.assertEqual(generated, [])
            self.assertIn("not overwritten", errors[0])
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep this file")
            fetch.assert_not_called()
            generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
