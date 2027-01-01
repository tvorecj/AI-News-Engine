import unittest

from news_editor import (
    filter_news_document,
    is_official_primary_source,
    score_news_item,
    select_top_news,
)


def story(title, source="OpenAI", link="https://openai.com/news/example"):
    return {
        "source": source,
        "title": title,
        "link": link,
        "published": "2026-12-24T00:00:00Z",
    }


class NewsEditorTests(unittest.TestCase):
    def test_selects_an_interesting_widely_useful_official_story(self):
        candidate = story(
            "OpenAI launches a new AI tool that helps people translate speech "
            "in everyday life"
        )

        selected = select_top_news([candidate])

        self.assertEqual(selected, [candidate])
        self.assertGreaterEqual(score_news_item(candidate).total, 8)

    def test_rejects_narrow_corporate_and_financial_news(self):
        candidate = story(
            "OpenAI reports quarterly profits as its IPO valuation rises"
        )

        self.assertEqual(select_top_news([candidate]), [])
        self.assertGreater(score_news_item(candidate).narrow_topic_penalty, 0)

    def test_financial_metrics_do_not_gain_significance_from_large_amounts(self):
        candidate = story(
            "OpenAI reports $5 billion quarterly profit and $20 billion revenue"
        )

        self.assertEqual(select_top_news([candidate]), [])
        self.assertGreater(score_news_item(candidate).narrow_topic_penalty, 0)

    def test_usage_counts_do_not_automatically_qualify_a_technology_story(self):
        with_counts = story("A new AI app reaches 10 million users and 2 million downloads")
        with_different_counts = story("A new AI app reaches 10 users and 2 downloads")

        self.assertEqual(select_top_news([with_counts]), [])
        self.assertEqual(select_top_news([with_different_counts]), [])
        self.assertEqual(
            score_news_item(with_counts),
            score_news_item(with_different_counts),
        )

    def test_technology_performance_metric_with_improvement_is_practical(self):
        with_measurement = story(
            "A new AI chip improves processing speed by 40 percent"
        )
        without_measurement = story("A new AI chip improves processing speed")

        self.assertEqual(select_top_news([with_measurement]), [with_measurement])
        self.assertEqual(
            score_news_item(with_measurement),
            score_news_item(without_measurement),
        )
        self.assertGreater(score_news_item(with_measurement).practical_value, 0)

    def test_keeps_practical_technology_news_with_financial_context(self):
        candidate = story(
            "OpenAI secures funding for a new AI tool that helps millions of patients"
        )

        self.assertEqual(select_top_news([candidate]), [candidate])
        self.assertEqual(score_news_item(candidate).narrow_topic_penalty, 0)

    def test_funding_with_technology_performance_breakthrough_is_kept(self):
        candidate = story(
            "OpenAI raises funding for a new AI model that doubles processing speed"
        )

        self.assertEqual(select_top_news([candidate]), [candidate])
        self.assertEqual(score_news_item(candidate).narrow_topic_penalty, 0)

    def test_selects_ukrainian_technology_headlines(self):
        candidate = story(
            "Новий акумулятор для електромобіля заряджається швидше "
            "та допомагає водіям долати більші відстані"
        )

        self.assertEqual(select_top_news([candidate]), [candidate])
        self.assertIn(
            "електромобілі та акумулятори",
            score_news_item(candidate).matched_topics,
        )

    def test_selects_english_cybersecurity_headlines(self):
        candidate = story(
            "A new cybersecurity app blocks phishing attacks for millions of people"
        )

        self.assertEqual(select_top_news([candidate]), [candidate])
        self.assertIn("кібербезпека", score_news_item(candidate).matched_topics)

    def test_selects_smartphone_news_with_practical_value(self):
        candidate = story(
            "Нове оновлення смартфона допомагає людям виявляти шахрайські дзвінки"
        )

        self.assertEqual(select_top_news([candidate]), [candidate])
        self.assertIn(
            "смартфони та застосунки",
            score_news_item(candidate).matched_topics,
        )

    def test_recognizes_quantum_and_scientific_discovery_topics(self):
        candidate = story(
            "Researchers unveil a new quantum sensor for medical diagnosis"
        )

        topics = score_news_item(candidate).matched_topics

        self.assertIn("квантові технології", topics)
        self.assertIn("медицина", topics)
        self.assertIn("наукові відкриття", topics)

    def test_editorial_score_threshold_includes_eight_and_rejects_below(self):
        threshold_story = story("AI for everyone")
        below_threshold_story = story("AI")

        self.assertEqual(score_news_item(threshold_story).total, 8)
        self.assertEqual(score_news_item(below_threshold_story).total, 6)
        self.assertEqual(select_top_news([threshold_story]), [threshold_story])
        self.assertEqual(select_top_news([below_threshold_story]), [])

    def test_equal_scores_keep_original_input_order(self):
        first = story(
            "OpenAI launches new AI robot to help people at home",
            link="https://openai.com/news/first",
        )
        second = story(
            "OpenAI launches new AI robot to help people at home",
            link="https://openai.com/news/second",
        )

        self.assertEqual(select_top_news([first, second]), [first, second])

    def test_empty_candidates_return_an_empty_list(self):
        self.assertEqual(select_top_news([]), [])

    def test_preserves_original_news_without_adding_or_rewriting_facts(self):
        candidate = story(
            "OpenAI launches a new AI tool that helps people translate speech"
        )
        original = dict(candidate)
        selected = select_top_news([candidate])

        self.assertEqual(selected, [original])
        self.assertEqual(candidate, original)
        self.assertEqual(set(selected[0]), set(original))

    def test_rejects_non_official_or_mismatched_article_hosts(self):
        self.assertFalse(
            is_official_primary_source(
                story(
                    "New AI breakthrough",
                    link="https://openai.com.attacker.test/story",
                )
            )
        )
        self.assertFalse(
            is_official_primary_source(
                story(
                    "New AI breakthrough",
                    source="OpenAI",
                    link="https://blogs.microsoft.com/story",
                )
            )
        )

    def test_accepts_https_official_domains_for_all_configured_sources(self):
        source_domains = {
            "Microsoft": "microsoft.com",
            "OpenAI": "openai.com",
            "Google AI": "blog.google",
            "NVIDIA": "nvidia.com",
            "Meta": "about.fb.com",
            "Samsung": "samsung.com",
            "Mistral AI": "mistral.ai",
            "Amazon AWS": "aws.amazon.com",
            "Apple": "apple.com",
            "IBM": "ibm.com",
            "Ollama": "ollama.com",
            "Hugging Face": "huggingface.co",
            "ComfyUI": "blog.comfy.org",
            "GitHub Copilot": "github.blog",
            "GitHub Changelog": "github.blog",
            "Google Research": "research.google",
            "Salesforce": "salesforce.com",
            "Databricks": "databricks.com",
            "ElevenLabs": "elevenlabs.io",
            "Anthropic": "anthropic.com",
            "Adobe Developer": "blog.developer.adobe.com",
            "Qualcomm": "qualcomm.com",
            "Alibaba Qwen": "qwen.ai",
            "DeepSeek": "deepseek.com",
            "MiniMax": "minimax.io",
            "SenseTime": "sensetime.com",
        }

        for source, domain in source_domains.items():
            with self.subTest(source=source):
                self.assertTrue(
                    is_official_primary_source(
                        story(
                            "AI for everyone",
                            source=source,
                            link=f"https://{domain}/story",
                        )
                    )
                )
                self.assertTrue(
                    is_official_primary_source(
                        story(
                            "AI for everyone",
                            source=source,
                            link=f"https://news.{domain}/story",
                        )
                    )
                )

    def test_rejects_http_and_lookalike_hosts_for_configured_sources(self):
        self.assertFalse(
            is_official_primary_source(
                story(
                    "AI for everyone",
                    source="DeepSeek",
                    link="http://deepseek.com/story",
                )
            )
        )
        self.assertFalse(
            is_official_primary_source(
                story(
                    "AI for everyone",
                    source="Adobe Developer",
                    link="https://blog.adobe.com/story",
                )
            )
        )
        self.assertFalse(
            is_official_primary_source(
                story(
                    "AI for everyone",
                    source="Amazon AWS",
                    link="https://news.amazon.com/story",
                )
            )
        )
        self.assertFalse(
            is_official_primary_source(
                story(
                    "AI for everyone",
                    source="GitHub Copilot",
                    link="https://github.com.attacker.test/story",
                )
            )
        )
        self.assertFalse(
            is_official_primary_source(
                story(
                    "AI for everyone",
                    source="Google AI",
                    link="https://research.google/story",
                )
            )
        )

    def test_accepts_both_official_github_blog_domains(self):
        for source in ("GitHub Copilot", "GitHub Changelog"):
            for domain in ("github.blog", "blog.github.com"):
                with self.subTest(source=source, domain=domain):
                    self.assertTrue(
                        is_official_primary_source(
                            story(
                                "GitHub Blog publishes a new AI story",
                                source=source,
                                link=f"https://{domain}/story",
                            )
                        )
                    )

    def test_rejects_unlisted_github_domains_for_copilot_and_changelog(self):
        untrusted_hosts = (
            "github.com",
            "github.com.attacker.test",
            "blog.github.com.attacker.test",
        )
        for source in ("GitHub Copilot", "GitHub Changelog"):
            for host in untrusted_hosts:
                with self.subTest(source=source, host=host):
                    self.assertFalse(
                        is_official_primary_source(
                            story(
                                "GitHub Blog publishes a new AI story",
                                source=source,
                                link=f"https://{host}/story",
                            )
                        )
                    )

    def test_keeps_news_json_envelope_and_limits_selection_to_three(self):
        candidates = [
            story(
                "OpenAI launches a new AI tool that helps people translate speech",
                link="https://openai.com/news/" + str(index),
            )
            for index in range(4)
        ]
        document = {"status": "success", "news": candidates, "errors": {}}

        filtered = filter_news_document(document)

        self.assertEqual(filtered["status"], "success")
        self.assertEqual(filtered["errors"], {})
        self.assertEqual(filtered["news"], candidates[:3])
        self.assertEqual(document["news"], candidates)


if __name__ == "__main__":
    unittest.main()
