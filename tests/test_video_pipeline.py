import unittest

from video_pipeline import (
    DEFAULT_VIDEO_MODE,
    VIDEO_MODE_CONFIGS,
    VideoMode,
    build_video_plan,
)


class VideoPlanTests(unittest.TestCase):
    def test_selects_configured_mode_for_each_news_item(self):
        for mode in VideoMode:
            with self.subTest(mode=mode):
                news_item = {"video_mode": mode.value}
                if mode is VideoMode.ORIGINAL_VIDEO_UA:
                    news_item["original_video_permission"] = {
                        "confirmed": True,
                        "basis": "license",
                        "evidence": "license-record",
                    }
                plan = build_video_plan(news_item)

                self.assertEqual(plan.requested_mode, mode)
                self.assertEqual(plan.effective_mode, mode)
                self.assertEqual(plan.config, VIDEO_MODE_CONFIGS[mode])
                self.assertEqual(plan.config.language, "uk")
                self.assertEqual(plan.status, "planning_only")

    def test_defaults_to_ai_generated_mode_without_changing_news_schema(self):
        plan = build_video_plan({"title": "Новина"})

        self.assertEqual(plan.effective_mode, DEFAULT_VIDEO_MODE)
        self.assertFalse(plan.original_video_permitted)

    def test_original_mode_falls_back_without_explicit_permission(self):
        plan = build_video_plan(
            {
                "video_mode": VideoMode.ORIGINAL_VIDEO_UA.value,
                "source": "Official company website",
            }
        )

        self.assertEqual(plan.requested_mode, VideoMode.ORIGINAL_VIDEO_UA)
        self.assertEqual(plan.effective_mode, VideoMode.HYBRID_VIDEO)
        self.assertFalse(plan.original_video_permitted)
        self.assertIsNotNone(plan.fallback_reason)

    def test_original_mode_requires_confirmation_basis_and_evidence(self):
        permission_cases = (
            {"confirmed": True, "basis": "license"},
            {"confirmed": True, "basis": "license", "evidence": "  "},
            {
                "confirmed": False,
                "basis": "written_permission",
                "evidence": "permission-123",
            },
            {
                "confirmed": True,
                "basis": "official_website",
                "evidence": "https://example.test",
            },
        )
        for permission in permission_cases:
            with self.subTest(permission=permission):
                plan = build_video_plan(
                    {
                        "video_mode": VideoMode.ORIGINAL_VIDEO_UA.value,
                        "original_video_permission": permission,
                    }
                )
                self.assertEqual(plan.effective_mode, VideoMode.HYBRID_VIDEO)
                self.assertFalse(plan.original_video_permitted)

    def test_explicit_permission_allows_original_plan_without_trimming(self):
        plan = build_video_plan(
            {
                "video_mode": VideoMode.ORIGINAL_VIDEO_UA.value,
                "original_video_permission": {
                    "confirmed": True,
                    "basis": "written_permission",
                    "evidence": "permission-record-42",
                },
            }
        )

        self.assertEqual(plan.effective_mode, VideoMode.ORIGINAL_VIDEO_UA)
        self.assertTrue(plan.original_video_permitted)
        self.assertEqual(plan.config.duration_policy, "preserve_source_duration")
        self.assertIn("preserve_full_source_duration", plan.config.planned_steps)

    def test_invalid_mode_fails_explicitly(self):
        with self.assertRaisesRegex(ValueError, "Unsupported video_mode"):
            build_video_plan({"video_mode": "unknown"})


if __name__ == "__main__":
    unittest.main()
