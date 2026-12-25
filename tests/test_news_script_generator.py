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


def eligible_story(index=1):
    return {
        "title": (
            "OpenAI launches a new AI tool that helps people translate speech "
            f"in everyday life {index}"
        ),
        "source": "OpenAI",
        "published": "2026-12-23T00:00:00Z",
        "link": f"https://openai.com/news/{index}",
    }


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
        section["narration"] = "Короткий текст із джерела."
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

    def test_extracts_text_from_main_container(self):
        document = (
            "<html><main><h1>Article headline</h1>"
            "<div><p>The first article paragraph.</p>"
            "<p>The second article paragraph.</p></div></main></html>"
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "Article headline\nThe first article paragraph.\n"
            "The second article paragraph.",
        )

    def test_extracts_article_body_from_jsonld(self):
        document = (
            "<html><script type='application/ld+json'>"
            '{"@context":"https://schema.org","@graph":[{"@type":"NewsArticle",'
            '"articleBody":"First structured paragraph.\\nSecond structured paragraph."}]}'
            "</script><p>Short unrelated fallback.</p></html>"
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "First structured paragraph.\nSecond structured paragraph.",
        )

    def test_extracts_nested_inline_html_without_losing_text(self):
        document = (
            "<article><div><p>A report with <strong>important</strong> "
            "<a href='/details'>details</a>.</p></div></article>"
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "A report with important details.",
        )

    def test_excludes_navigation_recommendations_comments_and_buttons(self):
        document = (
            "<nav><p>Navigation link.</p></nav>"
            "<article><p>Article body.</p>"
            "<div class='related-articles'><p>Recommended story.</p></div>"
            "<div id='comments'><p>User comment.</p></div>"
            "<div role='button'>Button caption.</div>"
            "<button>Read more</button></article>"
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "Article body.",
        )

    def test_recovers_readable_text_from_malformed_html(self):
        document = (
            "<main><article><p>First paragraph with <strong>nested text."
            "<p>Second paragraph is still readable."
        )

        self.assertEqual(
            generator.extract_article_text(document),
            "First paragraph with nested text.\nSecond paragraph is still readable.",
        )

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


class FactExtractionTests(unittest.TestCase):
    def setUp(self):
        self.facts = [
            {
                "fact": f"Перевірений факт номер {index}.",
                "quote": f"Source evidence statement number {index}.",
            }
            for index in range(1, len(generator.SECTION_IDS) + 1)
        ]
        self.article_text = " ".join(
            item["quote"] for item in self.facts
        )
        self.batches = generator._chunk_article_text(self.article_text)
        self.evidence_spans = generator._build_fact_evidence_spans(
            self.batches[0]["text"], 0
        )
        self.span_ids_by_text = {
            span["text"]: span["id"] for span in self.evidence_spans
        }

    def _response(self, content, done_reason="stop", eval_count=321):
        return {
            "done_reason": done_reason,
            "eval_count": eval_count,
            "message": {"content": content},
        }

    def _model_content(self, facts, spans=None):
        span_ids = {
            span["text"]: span["id"]
            for span in (spans or self.evidence_spans)
        }
        return json.dumps(
            {
                "facts": [
                    {
                        "fact": item["fact"],
                        "evidence_id": span_ids[item["quote"]],
                    }
                    for item in facts
                ]
            },
            ensure_ascii=False,
        )

    def test_extracts_fact_with_verbatim_article_quote(self):
        content = self._model_content(self.facts)
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content),
        ) as request:
            with self.assertLogs(level="INFO") as captured:
                result = generator.extract_article_facts(
                    self.article_text, "New AI model announced", "Example News"
                )

        self.assertEqual(result, {"facts": self.facts})
        self.assertIn("received_facts=6", captured.output[0])
        self.assertIn("accepted_facts=6", captured.output[0])
        self.assertIn("chunks=1", captured.output[0])
        self.assertIn("done_reason=stop", captured.output[0])
        self.assertIn("eval_count=321", captured.output[0])
        request.assert_called_once()
        args = request.call_args.args
        self.assertEqual(args[0], generator.OLLAMA_API_URL)
        self.assertEqual(args[3], "ollama")
        body = args[1]
        self.assertEqual(body["model"], generator.DEFAULT_OLLAMA_MODEL)
        self.assertEqual(body["format"]["properties"]["facts"]["minItems"], 1)
        self.assertIn("ніколи не вигадуй", body["messages"][0]["content"])
        user_content = json.loads(body["messages"][1]["content"])
        self.assertEqual(user_content["evidence_spans"], self.evidence_spans)
        self.assertNotIn("source_article_chunk", user_content)
        self.assertEqual(user_content["previous_context"], "")
        item_schema = body["format"]["properties"]["facts"]["items"]
        self.assertEqual(item_schema["required"], ["fact", "evidence_id"])
        self.assertFalse(item_schema["additionalProperties"])
        self.assertEqual(
            item_schema["properties"]["evidence_id"]["enum"],
            [span["id"] for span in self.evidence_spans],
        )
        self.assertIn(
            "не повертай цитату",
            body["messages"][0]["content"].casefold(),
        )

    def test_rejects_fewer_than_six_facts(self):
        content = self._model_content(self.facts[:5])
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content, eval_count=250),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "Only 5 distinct verified facts"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_deduplicates_repeated_facts_before_checking_minimum(self):
        repeated_facts = [*self.facts[:5], self.facts[0]]
        content = self._model_content(repeated_facts)
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "Only 5 distinct verified facts"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_preserves_distinct_facts_supported_by_the_same_quote(self):
        facts = [dict(item) for item in self.facts]
        facts[1] = {
            "fact": "Окреме твердження, підтверджене спільною цитатою.",
            "quote": facts[0]["quote"],
        }
        content = self._model_content(facts)
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content),
        ):
            result = generator.extract_article_facts(
                self.article_text, "Title", "Publisher"
            )

        self.assertEqual(len(result["facts"]), 6)
        self.assertEqual(result["facts"][0]["quote"], result["facts"][1]["quote"])

    def test_rejects_unknown_evidence_id(self):
        content = json.dumps(
            {
                "facts": [
                    {
                        "fact": self.facts[0]["fact"],
                        "evidence_id": "UNKNOWN",
                    }
                ]
            }
        )
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "unknown evidence excerpt ID"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_rejects_fabricated_excerpt_even_when_id_is_known(self):
        fake_span = {"id": "B01S001", "text": "Quote absent from the source."}
        content = json.dumps(
            {
                "facts": [
                    {
                        "fact": self.facts[0]["fact"],
                        "evidence_id": fake_span["id"],
                    }
                ]
            }
        )
        with (
            patch.object(
                generator,
                "_build_fact_evidence_spans",
                return_value=[fake_span],
            ),
            patch.object(
                generator,
                "_request_model_response",
                return_value=self._response(content),
            ),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "does not appear verbatim"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_rejects_model_supplied_quote_text(self):
        content = json.dumps(
            {
                "facts": [
                    {
                        "fact": self.facts[0]["fact"],
                        "quote": self.facts[0]["quote"],
                    }
                ]
            }
        )
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(content),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "evidence ID"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_rejects_empty_response(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response("  "),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "empty fact-extraction response"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_rejects_malformed_json(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response('{"facts":'),
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError, "invalid JSON"
            ):
                generator.extract_article_facts(
                    self.article_text, "Title", "Publisher"
                )

    def test_response_content_is_not_logged_or_included_in_errors(self):
        private_article = "PRIVATE ARTICLE TEXT with a private fabricated statement."
        private_response = "PRIVATE MODEL RESPONSE that is not JSON"
        with (
            patch.object(
                generator,
                "_request_model_response",
                return_value=self._response(private_response),
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaises(generator.FactExtractionError) as raised:
                generator.extract_article_facts(
                    private_article, "Title", "Publisher"
                )

        self.assertNotIn(private_article, str(raised.exception))
        self.assertNotIn(private_response, str(raised.exception))
        diagnostics = "\n".join(captured.output)
        self.assertIn("received_facts=unknown", diagnostics)
        self.assertNotIn(private_article, diagnostics)
        self.assertNotIn(private_response, diagnostics)

    def test_diagnostics_do_not_include_article_or_model_content(self):
        private_article = "PRIVATE ARTICLE TEXT"
        private_response = "PRIVATE MODEL RESPONSE is not valid JSON"
        with (
            patch.object(
                generator,
                "_request_model_response",
                return_value=self._response(
                    private_response, done_reason="stop", eval_count=99
                ),
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaises(generator.FactExtractionError):
                generator.extract_article_facts(
                    private_article, "Private title", "Publisher"
                )

        diagnostics = "\n".join(captured.output)
        self.assertIn("received_facts=unknown", diagnostics)
        self.assertIn("accepted_facts=0", diagnostics)
        self.assertIn("done_reason=stop", diagnostics)
        self.assertIn("eval_count=99", diagnostics)
        self.assertNotIn(private_article, diagnostics)
        self.assertNotIn(private_response, diagnostics)
        self.assertNotIn("Private title", diagnostics)

    def test_request_failure_diagnostics_do_not_include_article_or_error_text(self):
        private_article = "PRIVATE ARTICLE TEXT with a private fact."
        private_error = "PRIVATE TRANSPORT DETAIL"
        with (
            patch.object(
                generator,
                "_request_model_response",
                side_effect=RuntimeError(private_error),
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaisesRegex(RuntimeError, private_error):
                generator.extract_article_facts(
                    private_article, "Private title", "Publisher"
                )

        diagnostics = "\n".join(captured.output)
        self.assertIn("chunks=1", diagnostics)
        self.assertNotIn(private_article, diagnostics)
        self.assertNotIn(private_error, diagnostics)
        self.assertNotIn("Private title", diagnostics)

    def test_splits_long_paragraphs_only_at_sentence_boundaries(self):
        sentences = [
            f"Evidence sentence {index} " + ("detail " * 600) + "."
            for index in range(1, 4)
        ]
        paragraph = " ".join(sentence.strip() for sentence in sentences)
        batches = generator._chunk_article_text(paragraph)

        self.assertGreater(len(batches), 1)
        for sentence in sentences:
            self.assertTrue(
                any(sentence.strip() in batch["text"] for batch in batches)
            )
        self.assertTrue(
            all(
                len(batch["text"]) <= generator.FACT_BATCH_CONTENT_CHARS
                and len(batch["context"]) <= generator.FACT_BATCH_CONTEXT_CHARS
                for batch in batches
            )
        )

    def test_extracts_long_article_across_bounded_batches(self):
        quotes = [f"Evidence paragraph {index}." for index in range(1, 7)]
        article_text = "\n".join(
            quote + " " + ("Supporting detail. " * 220)
            for quote in quotes
        )
        batches = generator._chunk_article_text(article_text)
        responses = []
        for index, (batch, quote) in enumerate(zip(batches, quotes), start=1):
            spans = generator._build_fact_evidence_spans(batch["text"], index - 1)
            evidence_id = next(span["id"] for span in spans if span["text"] == quote)
            responses.append(
                self._response(
                    json.dumps(
                        {
                            "facts": [
                                {
                                    "fact": f"Verified fact {index}.",
                                    "evidence_id": evidence_id,
                                }
                            ]
                        },
                        ensure_ascii=False,
                    ),
                    eval_count=40 + index,
                )
            )
        with patch.object(
            generator,
            "_request_model_response",
            side_effect=responses,
        ) as request:
            with self.assertLogs(level="INFO") as captured:
                result = generator.extract_article_facts(
                    article_text, "Title", "Publisher"
                )

        self.assertEqual(len(result["facts"]), 6)
        self.assertEqual(request.call_count, 6)
        self.assertIn("chunks=6", captured.output[-1])
        self.assertIn("received_facts=6", captured.output[-1])
        self.assertIn("accepted_facts=6", captured.output[-1])
        self.assertIn("eval_count=261", captured.output[-1])
        for call, batch, quote in zip(request.call_args_list, batches, quotes):
            user_content = json.loads(call.args[1]["messages"][1]["content"])
            spans = user_content["evidence_spans"]
            self.assertIn(quote, [span["text"] for span in spans])
            self.assertTrue(all(span["text"] in batch["text"] for span in spans))
            self.assertEqual(len({span["id"] for span in spans}), len(spans))
            self.assertNotIn("source_article_chunk", user_content)
            self.assertLessEqual(
                sum(len(span["text"]) for span in spans),
                generator.FACT_BATCH_CONTENT_CHARS,
            )
            self.assertLessEqual(
                len(user_content["previous_context"]),
                generator.FACT_BATCH_CONTEXT_CHARS,
            )

    def test_deduplicates_same_fact_across_batches(self):
        quotes = [f"Evidence paragraph {index}." for index in range(1, 7)]
        article_text = "\n".join(
            quote + " " + ("Supporting detail. " * 220)
            for quote in quotes
        )
        fact_texts = [
            "Repeated verified fact.",
            "Repeated verified fact.",
            "Verified fact three.",
            "Verified fact four.",
            "Verified fact five.",
            "Verified fact six.",
        ]
        batches = generator._chunk_article_text(article_text)
        responses = []
        for batch, fact, quote in zip(batches, fact_texts, quotes):
            spans = generator._build_fact_evidence_spans(
                batch["text"], len(responses)
            )
            evidence_id = next(span["id"] for span in spans if span["text"] == quote)
            responses.append(
                self._response(
                    json.dumps(
                        {
                            "facts": [
                                {"fact": fact, "evidence_id": evidence_id}
                            ]
                        },
                        ensure_ascii=False,
                    )
                )
            )
        with patch.object(
            generator, "_request_model_response", side_effect=responses
        ):
            with self.assertRaisesRegex(
                generator.FactExtractionError,
                "Only 5 distinct verified facts",
            ):
                generator.extract_article_facts(
                    article_text, "Title", "Publisher"
                )

    def test_rejects_article_exceeding_request_limit_without_calling_ollama(self):
        with patch.object(generator, "FACT_BATCH_CONTENT_CHARS", 100):
            article_text = "\n".join(
                f"Evidence paragraph {index}. " + ("detail " * 10)
                for index in range(7)
            )
            with patch.object(
                generator, "_request_model_response"
            ) as request:
                with self.assertRaisesRegex(
                    generator.FactExtractionError,
                    "maximum is 6",
                ):
                    generator.extract_article_facts(
                        article_text, "Title", "Publisher"
                    )

        request.assert_not_called()


class ScriptPlanningTests(unittest.TestCase):
    def setUp(self):
        self.verified_facts = {
            "facts": [
                {"fact": f"Verified fact {index}.", "quote": f"Exact quote {index}."}
                for index in range(len(generator.SECTION_IDS))
            ]
        }

    def _plan(self, scores=None, section_ids=None, fact_count=None):
        fact_count = fact_count or len(self.verified_facts["facts"])
        if scores is None:
            scores = [
                [5 if fact_index == section_index else 0 for fact_index in range(fact_count)]
                for section_index in range(len(generator.SECTION_IDS))
            ]
        section_ids = section_ids or list(generator.SECTION_IDS)
        return {
            "sections": [
                {
                    "id": section_id,
                    "fact_scores": [
                        {"fact_index": fact_index, "score": score}
                        for fact_index, score in enumerate(
                            scores[section_index][
                                : min(
                                    fact_count,
                                    generator.MAX_PLANNER_CANDIDATES_PER_SECTION,
                                )
                            ]
                        )
                    ],
                }
                for section_index, section_id in enumerate(section_ids)
            ]
        }

    def _mock_planner(self, plan):
        return patch.object(
            generator,
            "_request_model_response",
            return_value={
                "message": {
                    "content": json.dumps(plan, ensure_ascii=False)
                }
            },
        )

    def test_creates_six_sections_with_purpose_facts_quotes_and_word_targets(self):
        with self._mock_planner(self._plan()) as request:
            result = generator.plan_script_sections(
                self.verified_facts, "Title", "Publisher"
            )

        self.assertEqual(len(result["sections"]), 6)
        request_body = request.call_args.args[1]
        self.assertEqual(request_body["model"], generator.DEFAULT_OLLAMA_MODEL)
        self.assertEqual(request.call_args.args[3], "ollama")
        relevance_schema = request_body["format"]["properties"]["sections"][
            "items"
        ]["properties"]["fact_scores"]
        self.assertEqual(
            relevance_schema["items"]["properties"]["score"]["maximum"], 5
        )
        self.assertEqual(
            relevance_schema["maxItems"],
            min(
                len(self.verified_facts["facts"]),
                generator.MAX_PLANNER_CANDIDATES_PER_SECTION,
            ),
        )
        for index, section in enumerate(result["sections"]):
            self.assertEqual(set(section), {
                "id", "purpose", "key_facts", "quote_references", "target_words"
            })
            self.assertEqual(section["id"], generator.SECTION_IDS[index])
            self.assertEqual(section["purpose"], generator.SECTION_PURPOSES[section["id"]])
            self.assertEqual(
                section["key_facts"], [self.verified_facts["facts"][index]["fact"]]
            )
            self.assertEqual(
                section["quote_references"],
                [self.verified_facts["facts"][index]["quote"]],
            )
            self.assertEqual(
                section["target_words"],
                generator.SECTION_TARGET_WORDS[section["id"]],
            )

    def test_section_targets_include_a_25_percent_buffer(self):
        for section_id, minimum in generator.MIN_SECTION_WORDS.items():
            target = generator.SECTION_TARGET_WORDS[section_id]
            self.assertEqual(target, (minimum * 5 + 3) // 4)
            self.assertGreaterEqual(target, minimum * 1.2)
            self.assertLessEqual(target, minimum * 1.3)

    def test_accepts_all_facts_from_bounded_extraction_batches(self):
        fact_data = {
            "facts": [
                {"fact": f"Verified fact {index}.", "quote": f"Exact quote {index}."}
                for index in range(generator.MAX_EXTRACTED_FACTS)
            ]
        }
        with self._mock_planner(
            self._plan(fact_count=generator.MAX_EXTRACTED_FACTS)
        ):
            result = generator.plan_script_sections(fact_data, "Title", "Publisher")

        self.assertEqual(len(result["sections"]), len(generator.SECTION_IDS))

    def test_assigns_unique_facts_when_sections_share_top_candidates(self):
        scores = [
            [5, 4, 0, 0, 0, 0],
            [5, 0, 4, 0, 0, 0],
            [0, 5, 0, 4, 0, 0],
            [0, 0, 5, 0, 4, 0],
            [0, 0, 0, 5, 0, 4],
            [0, 0, 0, 0, 5, 0],
        ]
        with self._mock_planner(self._plan(scores=scores)):
            result = generator.plan_script_sections(
                self.verified_facts, "Title", "Publisher"
            )

        assigned_facts = [
            section["key_facts"][0] for section in result["sections"]
        ]
        expected_indices = [1, 0, 3, 2, 5, 4]
        self.assertEqual(
            assigned_facts,
            [
                self.verified_facts["facts"][index]["fact"]
                for index in expected_indices
            ],
        )
        self.assertEqual(len(set(assigned_facts)), len(generator.SECTION_IDS))

    def test_rejects_repeated_indices_within_one_relevance_list(self):
        plan = self._plan()
        plan["sections"][0]["fact_scores"][1]["fact_index"] = 0
        with self._mock_planner(plan):
            with self.assertRaisesRegex(
                generator.ScriptPlanningError, "repeats a fact index"
            ):
                generator.plan_script_sections(
                    self.verified_facts, "Title", "Publisher"
                )

    def test_rejects_meaningless_allocation(self):
        scores = [
            [5 if fact_index == section_index else 0 for fact_index in range(6)]
            for section_index in range(6)
        ]
        scores[4] = [1] * 6
        with self._mock_planner(self._plan(scores=scores)):
            with self.assertRaisesRegex(
                generator.ScriptPlanningError,
                "cannot be meaningfully assigned",
            ):
                generator.plan_script_sections(
                    self.verified_facts, "Title", "Publisher"
                )

    def test_rejects_sections_in_the_wrong_order(self):
        reordered = list(generator.SECTION_IDS)
        reordered[0], reordered[1] = reordered[1], reordered[0]
        with self._mock_planner(self._plan(section_ids=reordered)):
            with self.assertRaisesRegex(
                generator.ScriptPlanningError, "in order"
            ):
                generator.plan_script_sections(
                    self.verified_facts, "Title", "Publisher"
                )

    def test_plan_materializes_only_facts_and_quotes_from_verified_input(self):
        with self._mock_planner(self._plan()):
            result = generator.plan_script_sections(
                self.verified_facts, "Title", "Publisher"
            )

        planned_facts = [
            fact for section in result["sections"] for fact in section["key_facts"]
        ]
        planned_quotes = [
            quote
            for section in result["sections"]
            for quote in section["quote_references"]
        ]
        self.assertCountEqual(
            planned_facts,
            [item["fact"] for item in self.verified_facts["facts"]],
        )
        self.assertCountEqual(
            planned_quotes,
            [item["quote"] for item in self.verified_facts["facts"]],
        )

    def test_rejects_unknown_fact_indices(self):
        plan = self._plan()
        plan["sections"][0]["fact_scores"][0]["fact_index"] = len(
            self.verified_facts["facts"]
        )
        with self._mock_planner(plan):
            with self.assertRaisesRegex(
                generator.ScriptPlanningError, "unknown verified fact"
            ):
                generator.plan_script_sections(
                    self.verified_facts, "Title", "Publisher"
                )

    def test_rejects_insufficient_verified_facts_before_calling_ollama(self):
        insufficient = {
            "facts": self.verified_facts["facts"][:-1]
        }
        with patch.object(generator, "_request_model_response") as request:
            with self.assertRaisesRegex(
                generator.ScriptPlanningError, "At least six verified facts"
            ):
                generator.plan_script_sections(insufficient, "Title", "Publisher")

        request.assert_not_called()

    def test_rejects_malformed_json(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value={"message": {"content": '{"sections":'}},
        ):
            with self.assertRaisesRegex(
                generator.ScriptPlanningError, "invalid JSON"
            ):
                generator.plan_script_sections(
                    self.verified_facts, "Title", "Publisher"
                )


class ScriptSectionGenerationTests(unittest.TestCase):
    def setUp(self):
        self.quote = "Researchers announced a new AI model on Tuesday."
        self.fact = "Дослідники оголосили нову модель ШІ."
        self.section_plan = {
            "id": "introduction",
            "purpose": generator.SECTION_PURPOSES["introduction"],
            "key_facts": [self.fact],
            "quote_references": [self.quote],
            "target_words": generator.SECTION_TARGET_WORDS["introduction"],
        }
        self.verified_facts = {
            "facts": [{"fact": self.fact, "quote": self.quote}]
        }

    def _response(
        self,
        section_id="introduction",
        narration=None,
        quote=None,
        done_reason="stop",
        eval_count=17,
    ):
        return {
            "message": {
                "content": json.dumps(
                    {
                        "id": section_id,
                        "narration": narration
                        or " ".join(["Підтверджений факт."] * 20),
                        "evidence_quotes": [quote or self.quote],
                    },
                    ensure_ascii=False,
                )
            },
            "done_reason": done_reason,
            "eval_count": eval_count,
        }

    def test_generates_one_valid_section_with_verified_evidence(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(),
        ) as request:
            result = generator.generate_script_section(
                self.section_plan,
                self.verified_facts,
                "New AI model announced",
                "qwen3:4b",
            )

        self.assertEqual(result["id"], "introduction")
        self.assertGreaterEqual(
            generator._word_count(result["narration"]),
            self.section_plan["target_words"],
        )
        self.assertEqual(result["evidence_quotes"], [self.quote])
        body = request.call_args.args[1]
        self.assertEqual(body["model"], "qwen3:4b")
        self.assertEqual(body["format"]["properties"]["id"]["enum"], ["introduction"])
        self.assertEqual(request.call_args.args[3], "ollama")
        task = json.loads(body["messages"][1]["content"])
        self.assertEqual(task["section"]["minimum_words"], 30)
        self.assertEqual(
            task["section"]["target_words"],
            generator.SECTION_TARGET_WORDS["introduction"],
        )
        self.assertIn("природною українською", task["task"])
        self.assertIn("Не повторюй", task["task"])
        self.assertIn("не вигадуй", task["task"])

    def test_rejects_wrong_section_id(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(section_id="conclusion"),
        ):
            with self.assertRaisesRegex(
                generator.ScriptSectionGenerationError, "invalid section id"
            ):
                generator.generate_script_section(
                    self.section_plan, self.verified_facts, "Title"
                )

    def test_rejects_malformed_json(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value={"message": {"content": '{"id":'}},
        ):
            with self.assertRaisesRegex(
                generator.ScriptSectionGenerationError, "invalid JSON"
            ):
                generator.generate_script_section(
                    self.section_plan, self.verified_facts, "Title"
                )

    def test_rejects_fabricated_quote(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value=self._response(quote="A fabricated quote."),
        ):
            with self.assertRaisesRegex(
                generator.ScriptSectionGenerationError, "not verified"
            ):
                generator.generate_script_section(
                    self.section_plan, self.verified_facts, "Title"
                )

    def test_retries_a_short_section_once_and_accepts_sufficient_retry(self):
        with patch.object(
            generator,
            "_request_model_response",
            side_effect=[
                self._response(narration="Занадто коротко."),
                self._response(),
            ],
        ) as request:
            result = generator.generate_script_section(
                self.section_plan, self.verified_facts, "Title"
            )

        self.assertEqual(request.call_count, 2)
        retry_task = json.loads(request.call_args.args[1]["messages"][1]["content"])
        self.assertIn("retry_instruction", retry_task)
        self.assertEqual(
            retry_task["retry_context"],
            {
                "actual_words": 2,
                "minimum_words": 30,
                "recommended_target_words": 38,
            },
        )
        self.assertIn("має 2 слів", retry_task["retry_instruction"])
        self.assertIn("мінімум — 30", retry_task["retry_instruction"])
        self.assertIn("рекомендована ціль — 38", retry_task["retry_instruction"])
        self.assertGreaterEqual(
            generator._word_count(result["narration"]),
            self.section_plan["target_words"],
        )

    def test_raises_after_one_short_retry(self):
        with patch.object(
            generator,
            "_request_model_response",
            side_effect=[
                self._response(narration="Занадто коротко."),
                self._response(narration="Також замало."),
            ],
        ) as request:
            with self.assertRaisesRegex(
                generator.ScriptSectionGenerationError,
                "got 2 after one retry",
            ):
                generator.generate_script_section(
                    self.section_plan, self.verified_facts, "Title"
                )

        self.assertEqual(request.call_count, 2)

    def test_sensitive_article_and_response_text_are_not_logged(self):
        private_article = "PRIVATE ARTICLE TEXT never passed to this function"
        private_response = "PRIVATE MODEL TEXT"
        with (
            patch.object(
                generator,
                "_request_model_response",
                side_effect=[
                    self._response(
                        narration=private_response,
                        done_reason="stop",
                        eval_count=42,
                    ),
                    self._response(
                        narration=private_response,
                        done_reason="stop",
                        eval_count=43,
                    ),
                ],
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaises(generator.ScriptSectionGenerationError) as raised:
                generator.generate_script_section(
                    self.section_plan,
                    self.verified_facts,
                    private_article,
                )

        self.assertNotIn(private_article, str(raised.exception))
        self.assertNotIn(private_response, str(raised.exception))
        diagnostics = "\n".join(captured.output)
        self.assertIn("section=introduction", diagnostics)
        self.assertIn("words=3", diagnostics)
        self.assertIn("done_reason=stop", diagnostics)
        self.assertIn("eval_count=42", diagnostics)
        self.assertIn(f"num_predict={generator.OLLAMA_NUM_PREDICT}", diagnostics)
        self.assertNotIn(private_article, diagnostics)
        self.assertNotIn(private_response, diagnostics)


class ScriptAssemblyTests(unittest.TestCase):
    def _sections(self, words_per_section=45):
        sections = []
        quotes = []
        for index, section_id in enumerate(generator.SECTION_IDS):
            quote = f"Exact source quote {index}."
            quotes.append(quote)
            sections.append(
                {
                    "id": section_id,
                    "narration": " ".join(
                        ["Підтверджене"] * words_per_section
                    ),
                    "evidence_quotes": [quote],
                }
            )
        return sections, "\n".join(quotes)

    def test_assembles_sections_and_computes_duration(self):
        sections, article_text = self._sections()

        result = generator.assemble_script_sections(sections, article_text)

        expected_voiceover = "\n\n".join(
            section["narration"] for section in sections
        )
        word_count = generator._word_count(expected_voiceover)
        self.assertEqual(
            result["sections"],
            [
                {
                    "id": section["id"],
                    "narration": section["narration"].strip(),
                    "evidence_quotes": section["evidence_quotes"],
                }
                for section in sections
            ],
        )
        self.assertEqual(result["voiceover_text"], expected_voiceover)
        self.assertEqual(
            result["duration_seconds"],
            round(word_count / generator.WORDS_PER_MINUTE * 60),
        )
        self.assertGreaterEqual(result["duration_seconds"], 120)
        self.assertLessEqual(result["duration_seconds"], 300)

    def test_rejects_sections_in_the_wrong_order(self):
        sections, article_text = self._sections()
        sections[0], sections[1] = sections[1], sections[0]

        with self.assertRaisesRegex(
            generator.ScriptAssemblyError, "six required sections in order"
        ):
            generator.assemble_script_sections(sections, article_text)

    def test_rejects_a_missing_section(self):
        sections, article_text = self._sections()

        with self.assertRaisesRegex(
            generator.ScriptAssemblyError, "six required sections in order"
        ):
            generator.assemble_script_sections(sections[:-1], article_text)

    def test_rejects_fabricated_quotes(self):
        sections, article_text = self._sections()
        sections[0]["evidence_quotes"] = ["A fabricated quote."]

        with self.assertRaisesRegex(
            generator.ScriptAssemblyError, "not found in the article"
        ):
            generator.assemble_script_sections(sections, article_text)

    def test_rejects_insufficient_words(self):
        sections, article_text = self._sections(words_per_section=40)

        with self.assertRaisesRegex(
            generator.ScriptAssemblyError, "got 240"
        ):
            generator.assemble_script_sections(sections, article_text)

    def test_rejects_too_many_words(self):
        sections, article_text = self._sections(words_per_section=110)

        with self.assertRaisesRegex(
            generator.ScriptAssemblyError, "got 660"
        ):
            generator.assemble_script_sections(sections, article_text)

    def test_rejects_duration_outside_allowed_range(self):
        sections, article_text = self._sections()

        with patch.object(generator, "WORDS_PER_MINUTE", 1_000):
            with self.assertRaisesRegex(
                generator.ScriptAssemblyError, "outside 2–5 minutes"
            ):
                generator.assemble_script_sections(sections, article_text)


class VisualPlanGenerationTests(unittest.TestCase):
    def setUp(self):
        self.sections = [
            {
                "id": section_id,
                "narration": " ".join(["Підтверджене"] * 45),
                "evidence_quotes": [f"Перевірена цитата {index}."],
            }
            for index, section_id in enumerate(generator.SECTION_IDS)
        ]
        self.voiceover_text = "\n\n".join(
            section["narration"] for section in self.sections
        )
        self.duration_seconds = round(
            generator._word_count(self.voiceover_text)
            / generator.WORDS_PER_MINUTE
            * 60
        )
        self.visuals = [
            {
                "scene": index,
                "description": "Абстрактна візуалізація змісту розділу.",
                "asset_type": "original_ai_generated",
            }
            for index in range(1, len(generator.SECTION_IDS) + 1)
        ]

    def _mock_visuals(self, visuals):
        return patch.object(
            generator,
            "_request_model_response",
            return_value={
                "message": {
                    "content": json.dumps(visuals, ensure_ascii=False)
                }
            },
        )

    def _generate(self):
        return generator.generate_visual_plan(
            self.sections,
            self.voiceover_text,
            self.duration_seconds,
            "Технологічна новина",
        )

    def test_generates_compatible_scenes_mapped_to_section_order(self):
        with self._mock_visuals(self.visuals) as request:
            result = self._generate()

        self.assertEqual(len(result), len(generator.SECTION_IDS))
        for index, scene in enumerate(result):
            self.assertEqual(
                set(scene), {"scene", "description", "asset_type"}
            )
            self.assertEqual(scene["scene"], index + 1)
            self.assertTrue(scene["description"].startswith(
                ("Вступ", "Пояснення новини", "Чому це важливо",
                 "Практичні наслідки", "Майбутній вплив", "Висновок")[index]
            ))
            self.assertTrue(scene["description"].strip())
            self.assertEqual(scene["asset_type"], "original_ai_generated")
        body = request.call_args.args[1]
        self.assertEqual(body["model"], generator.DEFAULT_OLLAMA_MODEL)
        self.assertEqual(request.call_args.args[3], "ollama")
        self.assertEqual(
            body["format"]["minItems"], len(generator.SECTION_IDS)
        )

    def test_rejects_an_empty_scene_list(self):
        with self._mock_visuals([]):
            with self.assertRaisesRegex(
                generator.VisualPlanGenerationError, "one scene for each"
            ):
                self._generate()

    def test_rejects_non_sequential_scene_numbers(self):
        visuals = [dict(scene) for scene in self.visuals]
        visuals[2]["scene"] = 4
        with self._mock_visuals(visuals):
            with self.assertRaisesRegex(
                generator.VisualPlanGenerationError, "sequential numbering"
            ):
                self._generate()

    def test_rejects_missing_description(self):
        visuals = [dict(scene) for scene in self.visuals]
        visuals[0]["description"] = " "
        with self._mock_visuals(visuals):
            with self.assertRaisesRegex(
                generator.VisualPlanGenerationError, "sequential numbering"
            ):
                self._generate()

    def test_rejects_incorrect_asset_type(self):
        visuals = [dict(scene) for scene in self.visuals]
        visuals[0]["asset_type"] = "source_article_image"
        with self._mock_visuals(visuals):
            with self.assertRaisesRegex(
                generator.VisualPlanGenerationError, "original_ai_generated"
            ):
                self._generate()

    def test_rejects_malformed_json(self):
        with patch.object(
            generator,
            "_request_model_response",
            return_value={"message": {"content": "[not valid json"}},
        ):
            with self.assertRaisesRegex(
                generator.VisualPlanGenerationError, "invalid JSON"
            ):
                self._generate()

    def test_sensitive_inputs_are_not_logged_or_included_in_errors(self):
        private_title = "PRIVATE NEWS TITLE"
        private_narration = "PRIVATE NARRATION"
        private_response = "PRIVATE MODEL RESPONSE [invalid"
        sections = [dict(section) for section in self.sections]
        sections[0]["narration"] = private_narration
        voiceover = "\n\n".join(section["narration"] for section in sections)
        with (
            patch.object(
                generator,
                "_request_model_response",
                return_value={"message": {"content": private_response}},
            ),
            self.assertNoLogs(level="WARNING"),
        ):
            with self.assertRaises(
                generator.VisualPlanGenerationError
            ) as raised:
                generator.generate_visual_plan(
                    sections,
                    voiceover,
                    self.duration_seconds,
                    private_title,
                )

        self.assertNotIn(private_title, str(raised.exception))
        self.assertNotIn(private_narration, str(raised.exception))
        self.assertNotIn(private_response, str(raised.exception))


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

    def test_rejects_voiceover_outside_two_to_five_minute_range(self):
        script = valid_model_script()
        for section in script["sections"]:
            section["narration"] = "Короткий текст."

        with self.assertRaisesRegex(ValueError, "must contain"):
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
        self.assertGreaterEqual(script["duration_seconds"], 120)
        self.assertLessEqual(script["duration_seconds"], 300)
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

    def test_ollama_short_response_diagnostics_include_word_counts_without_text(self):
        script = valid_model_script()
        payload = {
            "done_reason": "stop",
            "eval_count": 123,
            "message": {
                "content": json.dumps(script, ensure_ascii=False),
                "thinking": "private model reasoning",
            },
        }

        diagnostics = generator._ollama_response_diagnostics(
            payload, 3_072, script
        )

        self.assertIn("done_reason=stop", diagnostics)
        self.assertIn("eval_count=123", diagnostics)
        self.assertIn("num_predict=3072", diagnostics)
        self.assertIn(f"content_chars={len(payload['message']['content'])}", diagnostics)
        self.assertIn("section_word_counts=", diagnostics)
        for section_id in generator.SECTION_IDS:
            self.assertRegex(diagnostics, rf"{section_id}:\d+")
        self.assertIn(
            f"voiceover_words={generator._word_count(script['sections'][0]['narration']) * 6}",
            diagnostics,
        )
        self.assertNotIn(script["sections"][0]["narration"], diagnostics)
        self.assertNotIn("private model reasoning", diagnostics)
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

    def test_ollama_regenerates_only_short_sections_with_word_targets(self):
        short_script = short_model_script()
        expanded_script = valid_model_script()
        response_bodies = [
            {"message": {"content": json.dumps(short_script, ensure_ascii=False)}},
            {
                "message": {
                    "content": json.dumps(
                        {"sections": expanded_script["sections"]},
                        ensure_ascii=False,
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

        self.assertGreaterEqual(
            generator._word_count(script["voiceover_text"]),
            generator.MIN_SCRIPT_WORDS,
        )
        self.assertEqual(opener.open.call_count, 2)
        retry_body = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(
            retry_body["format"]["properties"]["sections"]["items"]["properties"][
                "id"
            ]["enum"],
            list(generator.SECTION_IDS),
        )
        retry_task = json.loads(retry_body["messages"][-1]["content"])
        self.assertEqual(
            retry_task["minimum_words_by_section"],
            generator.MIN_SECTION_WORDS,
        )
        self.assertIn(ARTICLE, retry_task["source_article_text"])

    def test_ollama_refuses_to_pad_when_grounded_retry_is_still_short(self):
        short_script = short_model_script()
        response_bodies = [
            {"message": {"content": json.dumps(short_script, ensure_ascii=False)}},
            {
                "message": {
                    "content": json.dumps(
                        {"sections": short_script["sections"]}, ensure_ascii=False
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
            self.assertLogs(level="WARNING") as captured,
            self.assertRaisesRegex(
                ValueError,
                "не містить достатньо перевірених відомостей",
            ),
        ):
            generator.generate_script(
                story, ARTICLE, "DO_NOT_LOG_API_KEY", "qwen3:4b", backend="ollama"
            )

        self.assertEqual(opener.open.call_count, 2)
        diagnostics = "\n".join(captured.output)
        self.assertIn("Ollama short voiceover diagnostics", diagnostics)
        self.assertIn("Ollama short-section regeneration diagnostics", diagnostics)
        self.assertIn("section_word_counts=", diagnostics)
        self.assertIn("voiceover_words=24", diagnostics)
        self.assertNotIn("Короткий текст із джерела.", diagnostics)
        self.assertNotIn(ARTICLE, diagnostics)
        self.assertNotIn("DO_NOT_LOG_API_KEY", diagnostics)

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
    def test_editorial_filter_limits_generation_and_preserves_input(self):
        interesting_stories = [eligible_story(index) for index in range(1, 5)]
        uninteresting_story = {
            **eligible_story(5),
            "title": "OpenAI reports quarterly profits as its IPO valuation rises",
        }
        stories = [interesting_stories[0], uninteresting_story, *interesting_stories[1:]]
        document = {"status": "success", "news": stories, "errors": {}}
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "news.json"
            output_dir = Path(temp_dir) / "scripts"
            original_bytes = json.dumps(document, ensure_ascii=False).encode("utf-8")
            input_path.write_bytes(original_bytes)
            with (
                patch.object(generator, "fetch_article_text", return_value=ARTICLE) as fetch,
                patch.object(
                    generator,
                    "generate_script_staged",
                    return_value={"language": "uk"},
                ) as staged,
            ):
                paths = generator.generate_scripts(
                    input_path,
                    output_dir,
                    model="qwen3:4b",
                    backend="ollama",
                )

            self.assertEqual(len(paths), 3)
            self.assertEqual(
                [call.args[0] for call in fetch.call_args_list],
                [story["link"] for story in interesting_stories[:3]],
            )
            self.assertEqual(staged.call_count, 3)
            self.assertEqual(input_path.read_bytes(), original_bytes)

    def test_no_editorially_selected_stories_skip_generation_without_error(self):
        story = {
            **eligible_story(),
            "title": "OpenAI reports quarterly profits as its IPO valuation rises",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "news.json"
            output_dir = Path(temp_dir) / "scripts"
            input_path.write_text(
                json.dumps({"status": "success", "news": [story]}),
                encoding="utf-8",
            )
            with (
                patch.object(generator, "fetch_article_text") as fetch,
                patch.object(generator, "generate_script_staged") as staged,
                patch.object(generator, "generate_script") as legacy,
            ):
                self.assertEqual(
                    generator.generate_scripts(
                        input_path, output_dir, model="qwen3:4b", backend="ollama"
                    ),
                    [],
                )

            fetch.assert_not_called()
            staged.assert_not_called()
            legacy.assert_not_called()
            self.assertFalse(output_dir.exists())

    def test_generates_json_files_in_ranked_story_order(self):
        story = eligible_story()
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

            self.assertEqual(
                paths[0].name, f"01-{generator._slug(story['title'])}.json"
            )
            self.assertEqual(json.loads(paths[0].read_text(encoding="utf-8")), {"language": "uk"})

    def test_staged_pipeline_runs_steps_in_order_and_preserves_output_shape(self):
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        model_script = valid_model_script()
        sections = model_script["sections"]
        verified_facts = {
            "facts": [
                {"fact": f"Verified fact {index}.", "quote": ARTICLE.split(". ")[0] + "."}
                for index in range(len(generator.SECTION_IDS))
            ]
        }
        section_plan = {
            "sections": [
                {
                    "id": section_id,
                    "purpose": generator.SECTION_PURPOSES[section_id],
                    "key_facts": [verified_facts["facts"][index]["fact"]],
                    "quote_references": [verified_facts["facts"][index]["quote"]],
                    "target_words": generator.SECTION_TARGET_WORDS[section_id],
                }
                for index, section_id in enumerate(generator.SECTION_IDS)
            ]
        }
        visual_plan = [
            {
                "scene": index,
                "description": f"Сцена {index}.",
                "asset_type": "original_ai_generated",
            }
            for index in range(1, len(generator.SECTION_IDS) + 1)
        ]
        events = []
        real_assemble = generator.assemble_script_sections

        def extract(*args):
            events.append("extract")
            self.assertEqual(args[0], ARTICLE)
            return verified_facts

        def plan(*args):
            events.append("plan")
            self.assertIs(args[0], verified_facts)
            return section_plan

        def generate_section(section, facts, title, model):
            events.append(f"section:{section['id']}")
            self.assertIs(facts, verified_facts)
            return sections[generator.SECTION_IDS.index(section["id"])]

        def assemble(generated_sections, article_text):
            events.append("assemble")
            return real_assemble(generated_sections, article_text)

        def generate_visuals(generated_sections, voiceover, duration, title, model):
            events.append("visual")
            return visual_plan

        with (
            patch.object(generator, "extract_article_facts", side_effect=extract),
            patch.object(generator, "plan_script_sections", side_effect=plan),
            patch.object(
                generator, "generate_script_section", side_effect=generate_section
            ),
            patch.object(
                generator, "assemble_script_sections", side_effect=assemble
            ),
            patch.object(
                generator, "generate_visual_plan", side_effect=generate_visuals
            ),
        ):
            result = generator.generate_script_staged(story, ARTICLE, "qwen3:4b")

        self.assertEqual(
            events,
            [
                "extract",
                "plan",
                *(f"section:{section_id}" for section_id in generator.SECTION_IDS),
                "assemble",
                "visual",
            ],
        )
        self.assertEqual(
            set(result),
            {
                "source",
                "language",
                "duration_seconds",
                "sections",
                "voiceover_text",
                "visual_plan",
                "visual_asset_policy",
                "generated_at",
            },
        )
        self.assertEqual(result["language"], "uk")
        self.assertEqual(
            result["sections"],
            [
                {
                    "id": section["id"],
                    "narration": section["narration"].strip(),
                    "evidence_quotes": section["evidence_quotes"],
                }
                for section in sections
            ],
        )
        self.assertEqual(result["visual_plan"], visual_plan)

    def test_staged_pipeline_stops_on_invalid_extracted_facts(self):
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        with (
            patch.object(
                generator,
                "extract_article_facts",
                side_effect=generator.FactExtractionError("invalid fact evidence"),
            ),
            patch.object(generator, "plan_script_sections") as plan,
        ):
            with self.assertRaisesRegex(
                generator.StagedScriptGenerationError, "fact extraction"
            ):
                generator.generate_script_staged(story, ARTICLE)

        plan.assert_not_called()

    def test_staged_pipeline_stops_when_assembled_script_is_too_short(self):
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        facts = {"facts": []}
        plan = {
            "sections": [
                {"id": section_id}
                for section_id in generator.SECTION_IDS
            ]
        }
        short_sections = [
            {
                "id": section_id,
                "narration": "Короткий текст.",
                "evidence_quotes": [ARTICLE.split(". ")[0] + "."],
            }
            for section_id in generator.SECTION_IDS
        ]
        with (
            patch.object(generator, "extract_article_facts", return_value=facts),
            patch.object(generator, "plan_script_sections", return_value=plan),
            patch.object(
                generator,
                "generate_script_section",
                side_effect=short_sections,
            ),
            patch.object(generator, "generate_visual_plan") as visuals,
        ):
            with self.assertRaisesRegex(
                generator.StagedScriptGenerationError, "section assembly"
            ):
                generator.generate_script_staged(story, ARTICLE)

        visuals.assert_not_called()

    def test_staged_pipeline_stops_on_invalid_visual_plan(self):
        story = {
            "title": "New AI model announced",
            "source": "Example News",
            "published": "2026-12-23T00:00:00Z",
            "link": "https://example.test/article",
        }
        sections = valid_model_script()["sections"]
        facts = {"facts": []}
        plan = {"sections": [{"id": section_id} for section_id in generator.SECTION_IDS]}
        with (
            patch.object(generator, "extract_article_facts", return_value=facts),
            patch.object(generator, "plan_script_sections", return_value=plan),
            patch.object(
                generator, "generate_script_section", side_effect=sections
            ),
            patch.object(
                generator,
                "generate_visual_plan",
                side_effect=generator.VisualPlanGenerationError(
                    "invalid visual plan"
                ),
            ),
        ):
            with self.assertRaisesRegex(
                generator.StagedScriptGenerationError, "visual planning"
            ):
                generator.generate_script_staged(story, ARTICLE)

    def test_ollama_defaults_to_staged_and_fetches_article_once(self):
        story = eligible_story()
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "news.json"
            input_path.write_text(
                json.dumps({"news": [story]}, ensure_ascii=False),
                encoding="utf-8",
            )
            with (
                patch.object(
                    generator, "fetch_article_text", return_value=ARTICLE
                ) as fetch,
                patch.object(
                    generator,
                    "generate_script_staged",
                    return_value={"language": "uk"},
                ) as staged,
                patch.object(generator, "generate_script") as legacy,
            ):
                generator.generate_scripts(
                    input_path,
                    Path(temp_dir) / "scripts",
                    model="qwen3:4b",
                    backend="ollama",
                )

        fetch.assert_called_once_with(story["link"])
        staged.assert_called_once_with(story, ARTICLE, "qwen3:4b")
        legacy.assert_not_called()

    def test_legacy_generation_mode_remains_available_for_ollama(self):
        story = eligible_story()
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "news.json"
            input_path.write_text(
                json.dumps({"news": [story]}, ensure_ascii=False),
                encoding="utf-8",
            )
            with (
                patch.object(
                    generator, "fetch_article_text", return_value=ARTICLE
                ),
                patch.object(
                    generator,
                    "generate_script",
                    return_value={"language": "uk"},
                ) as legacy,
                patch.object(generator, "generate_script_staged") as staged,
            ):
                generator.generate_scripts(
                    input_path,
                    Path(temp_dir) / "scripts",
                    model="qwen3:4b",
                    backend="ollama",
                    generation_mode="legacy",
                )

        legacy.assert_called_once_with(story, ARTICLE, None, "qwen3:4b", "ollama")
        staged.assert_not_called()

    def test_cli_passes_selected_generation_mode(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(generator, "generate_scripts", return_value=[]) as generate,
        ):
            result = generator.main(
                [
                    "--backend",
                    "ollama",
                    "--generation-mode",
                    "staged",
                    "--model",
                    "local-model",
                ]
            )

        self.assertEqual(result, 0)
        self.assertEqual(generate.call_args.kwargs["generation_mode"], "staged")


if __name__ == "__main__":
    unittest.main()
