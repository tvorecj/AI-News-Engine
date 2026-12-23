import io
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import MagicMock, patch

import news_script_generator as generator


ARTICLE = (
    "Researchers announced a new AI model on Tuesday. "
    "The article says it is available to developers."
)
PUBLIC_DNS_RESULT = [
    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
]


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


def short_model_script():
    script = valid_model_script()
    for section in script["sections"]:
        section["narration"] = (
            "Короткий текст із джерела підтверджує новину та пояснює "
            "короткий контекст події. " * 2
        )
    return script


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

    def test_rejects_private_dns_answers_before_connecting(self):
        private_dns_result = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.10", 443))
        ]
        with (
            patch.object(generator.socket, "getaddrinfo", return_value=private_dns_result),
            patch.object(generator, "_PinnedHTTPSConnection") as connection,
        ):
            with self.assertRaisesRegex(ValueError, "non-public IP"):
                generator.fetch_article_text("https://news.example/article")

        connection.assert_not_called()

    def test_rejects_a_mixed_public_and_private_dns_answer(self):
        mixed_dns_result = PUBLIC_DNS_RESULT + [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))
        ]
        with (
            patch.object(generator.socket, "getaddrinfo", return_value=mixed_dns_result),
            patch.object(generator, "_PinnedHTTPSConnection") as connection,
        ):
            with self.assertRaisesRegex(ValueError, "non-public IP"):
                generator.fetch_article_text("https://news.example/article")

        connection.assert_not_called()

    def test_revalidates_dns_for_redirect_targets(self):
        redirect_response = MagicMock()
        redirect_response.status = 302
        redirect_response.getheader.side_effect = lambda name, default=None: (
            "https://internal.example/article" if name == "Location" else default
        )
        private_dns_result = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ]
        connection = MagicMock()
        connection.getresponse.return_value = redirect_response
        with (
            patch.object(
                generator.socket,
                "getaddrinfo",
                side_effect=[PUBLIC_DNS_RESULT, private_dns_result],
            ),
            patch.object(generator, "_PinnedHTTPSConnection", return_value=connection),
        ):
            with self.assertRaisesRegex(ValueError, "non-public IP"):
                generator.fetch_article_text("https://news.example/article")

        connection.close.assert_called_once()
        redirect_response.close.assert_called_once()

    def test_pins_article_connection_to_a_public_dns_answer(self):
        response = MagicMock()
        response.status = 200
        response.getheader.side_effect = lambda name, default=None: (
            "text/html; charset=utf-8" if name == "Content-Type" else default
        )
        response.read.return_value = b"<article><p>Public article text.</p></article>"
        connection = MagicMock()
        connection.getresponse.return_value = response
        with (
            patch.object(generator.socket, "getaddrinfo", return_value=PUBLIC_DNS_RESULT),
            patch.object(
                generator, "_PinnedHTTPSConnection", return_value=connection
            ) as pinned_connection,
        ):
            article_text = generator.fetch_article_text(
                "https://news.example/story"
            )

        self.assertEqual(article_text, "Public article text.")
        pinned_connection.assert_called_once_with(
            "news.example", PUBLIC_DNS_RESULT[0], generator.ARTICLE_TIMEOUT
        )
        connection.request.assert_called_once()
        self.assertEqual(connection.request.call_args.args[:2], ("GET", "/story"))
        connection.close.assert_called_once()
        response.close.assert_called_once()

    def test_rejects_http_redirects(self):
        response = MagicMock()
        response.status = 302
        response.getheader.side_effect = lambda name, default=None: (
            "http://news.example/insecure" if name == "Location" else default
        )
        connection = MagicMock()
        connection.getresponse.return_value = response
        with (
            patch.object(generator.socket, "getaddrinfo", return_value=PUBLIC_DNS_RESULT),
            patch.object(generator, "_PinnedHTTPSConnection", return_value=connection),
        ):
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                generator.fetch_article_text("https://news.example/story")

        connection.close.assert_called_once()
        response.close.assert_called_once()

    def test_rejects_non_https_and_nonstandard_port_article_urls(self):
        for url in (
            "http://news.example/article",
            "https://news.example:8443/article",
            "https://user:pass@news.example/article",
            "https://127.0.0.1/article",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                generator.fetch_article_text(url)


class ScriptValidationTests(unittest.TestCase):
    def test_accepts_grounded_script_and_builds_voiceover(self):
        script = valid_model_script()

        voiceover, words = generator._validate_script(script, ARTICLE)

        self.assertGreaterEqual(words, generator.MIN_SCRIPT_WORDS)
        self.assertEqual(len(voiceover.split("\n\n")), len(generator.SECTION_IDS))
        self.assertEqual(generator._script_type(words), "standard")

    def test_accepts_short_grounded_script_at_lower_bound(self):
        script = short_model_script()

        voiceover, words = generator._validate_script(script, ARTICLE)

        self.assertGreaterEqual(words, generator.MIN_SCRIPT_WORDS)
        self.assertLessEqual(words, generator.SHORT_SCRIPT_MAX_WORDS)
        self.assertEqual(generator._script_type(words), "short")

    def test_rejects_evidence_not_present_in_article(self):
        script = valid_model_script()
        script["sections"][1]["evidence_quotes"] = ["A claim absent from the source"]

        with self.assertRaisesRegex(ValueError, "not found in the article"):
            generator._validate_script(script, ARTICLE)

    def test_requires_source_evidence_in_every_section(self):
        for section_id in generator.SECTION_IDS:
            with self.subTest(section_id=section_id):
                script = valid_model_script()
                section = next(
                    item for item in script["sections"] if item["id"] == section_id
                )
                section["evidence_quotes"] = []

                with self.assertRaisesRegex(
                    ValueError, f"Section {section_id} needs source evidence"
                ):
                    generator._validate_script(script, ARTICLE)

    def test_rejects_unlicensed_source_media_suggestions(self):
        script = valid_model_script()
        script["visual_plan"][0]["asset_type"] = "source_article_image"

        with self.assertRaisesRegex(ValueError, "original AI-generated visual"):
            generator._validate_script(script, ARTICLE)

    def test_rejects_voiceover_below_minimum_word_count(self):
        script = valid_model_script()
        for section in script["sections"]:
            section["narration"] = "Короткий текст."

        with self.assertRaisesRegex(ValueError, "дозволимий мінімум|must contain"):
            generator._validate_script(script, ARTICLE)

    def test_rejects_voiceover_that_exceeds_word_limit(self):
        script = valid_model_script()
        for section in script["sections"]:
            section["narration"] = " ".join(["Підтверджений факт."] * 55)

        with self.assertRaisesRegex(ValueError, "got 660"):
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
        self.assertGreater(script["duration_seconds"], 0)
        self.assertEqual(script["script_type"], "standard")
        self.assertEqual(len(script["sections"]), len(generator.SECTION_IDS))

    def test_ollama_uses_fixed_local_endpoint_without_api_key(self):
        response_body = {
            "message": {
                "content": json.dumps(valid_model_script(), ensure_ascii=False)
            }
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(response_body).encode("utf-8")
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(
            generator.urllib.request, "build_opener", return_value=opener
        ) as build_opener:
            script = generator.generate_script(
                story, ARTICLE, None, "local-model:latest", backend="ollama"
            )

        request = opener.open.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertNotIn("Authorization", request.headers)
        proxy_handler, redirect_handler = build_opener.call_args.args
        self.assertEqual(proxy_handler.proxies, {})
        self.assertIsInstance(redirect_handler, generator._NoRedirectHandler)
        self.assertEqual(body["model"], "local-model:latest")
        self.assertFalse(body["stream"])
        self.assertFalse(body["think"])
        self.assertEqual(body["format"], generator.OLLAMA_SCRIPT_SCHEMA)
        self.assertEqual(body["options"]["num_ctx"], 12_288)
        self.assertEqual(body["options"]["num_predict"], generator.OLLAMA_NUM_PREDICT)
        self.assertEqual(len(script["sections"]), len(generator.SECTION_IDS))

    def test_ollama_diagnoses_truncated_json_without_logging_model_content(self):
        private_content = '{"sections": ["private response text'
        truncated_response = {
            "done_reason": "length",
            "eval_count": generator.OLLAMA_NUM_PREDICT,
            "message": {
                "content": private_content,
                "thinking": "private internal reasoning",
            },
        }
        valid_response = {
            "message": {
                "content": json.dumps(valid_model_script(), ensure_ascii=False)
            }
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [
            json.dumps(truncated_response).encode("utf-8"),
            json.dumps(valid_response).encode("utf-8"),
        ]
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(generator.urllib.request, "build_opener", return_value=opener),
            self.assertLogs(level="WARNING") as captured,
        ):
            generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        diagnostics = "\n".join(captured.output)
        self.assertIn("done_reason=length", diagnostics)
        self.assertIn(f"eval_count={generator.OLLAMA_NUM_PREDICT}", diagnostics)
        self.assertIn(f"content_chars={len(private_content)}", diagnostics)
        self.assertIn("content_json=invalid", diagnostics)
        self.assertIn("truncation_suspected=True", diagnostics)
        self.assertNotIn(private_content, diagnostics)
        self.assertNotIn("private internal reasoning", diagnostics)
        self.assertNotIn(ARTICLE, diagnostics)

    def test_ollama_http_error_does_not_log_response_body(self):
        private_body = b"private article text and internal reasoning"
        opener = MagicMock()
        opener.open.side_effect = HTTPError(
            generator.OLLAMA_API_URL,
            500,
            "server error",
            {},
            io.BytesIO(private_body),
        )
        with (
            patch.object(generator.urllib.request, "build_opener", return_value=opener),
            self.assertRaisesRegex(RuntimeError, "Ollama returned HTTP 500") as raised,
        ):
            generator._request_model_response(
                generator.OLLAMA_API_URL, {}, {}, "ollama"
            )

        self.assertNotIn(private_body.decode(), str(raised.exception))

    def test_ollama_retries_an_invalid_structure_once(self):
        invalid_response = {"message": {"content": '{"visual_plan": []}'}}
        valid_response = {
            "message": {
                "content": json.dumps(valid_model_script(), ensure_ascii=False)
            }
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [
            json.dumps(invalid_response).encode("utf-8"),
            json.dumps(valid_response).encode("utf-8"),
        ]
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        opener = MagicMock()
        opener.open.return_value = response

        with patch.object(
            generator.urllib.request, "build_opener", return_value=opener
        ):
            script = generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(len(script["sections"]), len(generator.SECTION_IDS))
        self.assertEqual(opener.open.call_count, 2)
        retry_body = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(retry_body["messages"][-1]["role"], "user")

    def test_ollama_accepts_and_labels_short_grounded_script(self):
        short_script = short_model_script()
        response_body = {
            "message": {"content": json.dumps(short_script, ensure_ascii=False)}
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(response_body).encode("utf-8")
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with patch.object(
            generator.urllib.request, "build_opener", return_value=opener
        ):
            script = generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        words = generator._word_count(script["voiceover_text"])
        self.assertGreaterEqual(words, generator.MIN_SCRIPT_WORDS)
        self.assertLessEqual(words, generator.SHORT_SCRIPT_MAX_WORDS)
        self.assertEqual(script["script_type"], "short")
        self.assertEqual(opener.open.call_count, 1)

    def test_failed_section_expansion_rejects_shorter_replacement(self):
        script = short_model_script()
        original = script["sections"][0]
        shorter = {
            "id": "introduction",
            "narration": "Коротко.",
            "evidence_quotes": ["Researchers announced a new AI model on Tuesday."],
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(
            {
                "message": {
                    "content": json.dumps(
                        {"sections": [shorter]}, ensure_ascii=False
                    )
                }
            }
        ).encode("utf-8")
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(
                generator.urllib.request, "build_opener", return_value=opener
            ),
            self.assertRaisesRegex(
                ValueError, "shorter or unchanged text"
            ),
        ):
            generator._regenerate_sections(
                story,
                ARTICLE,
                script,
                ["introduction"],
                "qwen3:4b",
                "ollama",
                generator.OLLAMA_API_URL,
                {"Content-Type": "application/json"},
                require_expansion=True,
            )

        self.assertEqual(
            script["sections"][0]["narration"],
            original["narration"],
        )

    def test_ollama_rejects_grounded_script_below_120_words(self):
        short_script = short_model_script()
        for section in short_script["sections"]:
            section["narration"] = "Короткий текст."
        response_body = {
            "message": {"content": json.dumps(short_script, ensure_ascii=False)}
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(response_body).encode("utf-8")
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(
                generator.urllib.request, "build_opener", return_value=opener
            ),
            self.assertRaisesRegex(
                ValueError,
                "допустимий мінімум",
            ),
        ):
            generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(opener.open.call_count, 1)

    def test_ollama_regenerates_only_sections_missing_evidence(self):
        original_script = valid_model_script()
        conclusion = original_script["sections"][-1]
        conclusion["evidence_quotes"] = []
        regenerated_section = {
            **conclusion,
            "evidence_quotes": ["The article says it is available to developers."],
        }
        response_bodies = [
            {"message": {"content": json.dumps(original_script, ensure_ascii=False)}},
            {
                "message": {
                    "content": json.dumps(
                        {"sections": [regenerated_section]}, ensure_ascii=False
                    )
                }
            },
        ]
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [
            json.dumps(body).encode("utf-8") for body in response_bodies
        ]
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with patch.object(
            generator.urllib.request, "build_opener", return_value=opener
        ):
            script = generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(len(script["sections"]), len(generator.SECTION_IDS))
        self.assertEqual(
            script["sections"][-1]["evidence_quotes"],
            ["The article says it is available to developers."],
        )
        self.assertEqual(opener.open.call_count, 2)
        retry_body = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(
            retry_body["format"]["properties"]["sections"]["items"]["properties"][
                "id"
            ]["enum"],
            ["conclusion"],
        )
        retry_task = json.loads(retry_body["messages"][-1]["content"])
        self.assertEqual(retry_task["sections_to_regenerate"], ["conclusion"])
        self.assertIn(ARTICLE, retry_task["source_article_text"])

    def test_ollama_section_regeneration_rejects_fabricated_quotes(self):
        invalid_script = valid_model_script()
        invalid_script["sections"][-1]["evidence_quotes"] = []
        regenerated_section = {
            **invalid_script["sections"][-1],
            "evidence_quotes": ["A fabricated statement not in the article."],
        }
        response_bodies = [
            {"message": {"content": json.dumps(invalid_script, ensure_ascii=False)}},
            {
                "message": {
                    "content": json.dumps(
                        {"sections": [regenerated_section]}, ensure_ascii=False
                    )
                }
            },
        ]
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [
            json.dumps(body).encode("utf-8") for body in response_bodies
        ]
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(
                generator.urllib.request, "build_opener", return_value=opener
            ),
            self.assertRaisesRegex(ValueError, "not found in the article"),
        ):
            generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(opener.open.call_count, 2)

    def test_ollama_section_regeneration_rejects_missing_evidence_again(self):
        invalid_script = valid_model_script()
        invalid_script["sections"][-1]["evidence_quotes"] = []
        regenerated_section = invalid_script["sections"][-1]
        response_bodies = [
            {"message": {"content": json.dumps(invalid_script, ensure_ascii=False)}},
            {
                "message": {
                    "content": json.dumps(
                        {"sections": [regenerated_section]}, ensure_ascii=False
                    )
                }
            },
        ]
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [
            json.dumps(body).encode("utf-8") for body in response_bodies
        ]
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(
                generator.urllib.request, "build_opener", return_value=opener
            ),
            self.assertRaisesRegex(
                ValueError, "Section conclusion needs source evidence"
            ),
        ):
            generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(opener.open.call_count, 2)

    def test_ollama_retry_does_not_allow_unsupported_evidence(self):
        invalid_script = valid_model_script()
        invalid_script["sections"][0]["evidence_quotes"] = ["Unsupported quote."]
        response_body = {
            "message": {
                "content": json.dumps(invalid_script, ensure_ascii=False)
            }
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(response_body).encode("utf-8")
        opener = MagicMock()
        opener.open.return_value = response
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }

        with (
            patch.object(
                generator.urllib.request, "build_opener", return_value=opener
            ),
            self.assertRaisesRegex(ValueError, "not found in the article"),
        ):
            generator.generate_script(
                story, ARTICLE, None, "qwen3:4b", backend="ollama"
            )

        self.assertEqual(opener.open.call_count, 2)

    def test_ollama_cli_does_not_require_openai_key(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(generator, "generate_scripts", return_value=[]) as generate,
        ):
            self.assertEqual(
                generator.main(["--backend", "ollama", "--model", "local-model"]),
                0,
            )

        self.assertEqual(
            generate.call_args.args,
            ("news.json", "scripts", None, "local-model", "ollama"),
        )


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
