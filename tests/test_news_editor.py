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
            "OpenAI reports quarterly revenue and announces leadership changes"
        )

        self.assertEqual(select_top_news([candidate]), [])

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
