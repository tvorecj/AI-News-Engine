"""Planning and policy checks for Ukrainian video production.

This module describes production plans only; it does not generate or publish videos.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Tuple


class VideoMode(str, Enum):
    ORIGINAL_VIDEO_UA = "ORIGINAL_VIDEO_UA"
    HYBRID_VIDEO = "HYBRID_VIDEO"
    AI_GENERATED_VIDEO = "AI_GENERATED_VIDEO"


class PermissionBasis(str, Enum):
    LICENSE = "license"
    WRITTEN_PERMISSION = "written_permission"


DEFAULT_VIDEO_MODE = VideoMode.AI_GENERATED_VIDEO


@dataclass(frozen=True)
class VideoModeConfig:
    language: str
    planned_steps: Tuple[str, ...]
    duration_policy: str
    uses_original_video: bool


VIDEO_MODE_CONFIGS = {
    VideoMode.ORIGINAL_VIDEO_UA: VideoModeConfig(
        language="uk",
        planned_steps=(
            "verify_original_media_permission",
            "translate_voiceover_to_ukrainian",
            "create_ukrainian_subtitles",
            "preserve_full_source_duration",
        ),
        duration_policy="preserve_source_duration",
        uses_original_video=True,
    ),
    VideoMode.HYBRID_VIDEO: VideoModeConfig(
        language="uk",
        planned_steps=(
            "write_ukrainian_script",
            "select_permitted_photos_and_video",
            "identify_missing_scenes",
            "plan_ai_visuals_for_missing_scenes",
            "create_ukrainian_voiceover_and_subtitles",
        ),
        duration_policy="content_determined",
        uses_original_video=False,
    ),
    VideoMode.AI_GENERATED_VIDEO: VideoModeConfig(
        language="uk",
        planned_steps=(
            "write_ukrainian_script",
            "plan_original_ai_visuals",
            "create_ukrainian_voiceover_and_subtitles",
        ),
        duration_policy="content_determined",
        uses_original_video=False,
    ),
}


@dataclass(frozen=True)
class VideoProductionPlan:
    requested_mode: VideoMode
    effective_mode: VideoMode
    config: VideoModeConfig
    original_video_permitted: bool
    fallback_reason: Optional[str]
    status: str = "planning_only"


def _permission_is_confirmed(news_item: Mapping[str, object]) -> bool:
    permission = news_item.get("original_video_permission")
    if not isinstance(permission, Mapping):
        return False

    confirmed = permission.get("confirmed") is True
    try:
        basis = PermissionBasis(permission.get("basis"))
    except (TypeError, ValueError):
        return False

    evidence = permission.get("evidence")
    return confirmed and isinstance(evidence, str) and bool(evidence.strip())


def build_video_plan(news_item: Mapping[str, object]) -> VideoProductionPlan:
    """Build a non-executing plan for one news item.

    Missing mode selections use AI_GENERATED_VIDEO, which does not rely on source
    video. Official-source metadata is deliberately not treated as permission.
    """
    raw_mode = news_item.get("video_mode", DEFAULT_VIDEO_MODE.value)
    try:
        requested_mode = VideoMode(raw_mode)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Unsupported video_mode: {raw_mode!r}") from error

    if requested_mode is VideoMode.ORIGINAL_VIDEO_UA:
        if _permission_is_confirmed(news_item):
            effective_mode = requested_mode
            fallback_reason = None
            original_video_permitted = True
        else:
            effective_mode = VideoMode.HYBRID_VIDEO
            fallback_reason = "Original-media permission is not explicitly confirmed."
            original_video_permitted = False
    else:
        effective_mode = requested_mode
        fallback_reason = None
        original_video_permitted = False

    return VideoProductionPlan(
        requested_mode=requested_mode,
        effective_mode=effective_mode,
        config=VIDEO_MODE_CONFIGS[effective_mode],
        original_video_permitted=original_video_permitted,
        fallback_reason=fallback_reason,
    )
