"""Recipe generator expanding an episode into discrete Short generation specifications."""

from __future__ import annotations

from ..generation import GenerationConfig
from .model import AutopilotConfig, AutopilotShortSpec


def build_episode_short_specs(
    config: AutopilotConfig,
    episode_index: int = 1,
) -> list[AutopilotShortSpec]:
    """Build the list of Short specifications to produce for a single episode."""
    types = config.short_types
    specs: list[AutopilotShortSpec] = []

    # 1. Hindi Full Episode Story Recap (AI Narrated)
    if types.enable_hindi_recap:
        specs.append(
            AutopilotShortSpec(
                spec_id=f"ep{episode_index}_hindi_recap",
                kind="hindi_recap",
                title_prefix="[Hindi Recap]",
                language="hi",
                voice=types.hindi_voice,
                render_profile="anime_recap",
                target_duration_s=types.recap_duration_s,
                source_volume=0.0,
                narration_volume=1.0,
                speech_rate=1.15,
            )
        )

    # 2. English Full Episode Story Recap (AI Narrated)
    if types.enable_english_recap:
        specs.append(
            AutopilotShortSpec(
                spec_id=f"ep{episode_index}_english_recap",
                kind="english_recap",
                title_prefix="[Story Explainer]",
                language="en",
                voice=types.english_voice,
                render_profile="anime_recap",
                target_duration_s=types.recap_duration_s,
                source_volume=0.0,
                narration_volume=1.0,
                speech_rate=1.10,
            )
        )

    # 3. Real Exciting Action / Chase Scene Clips (Original Audio)
    if types.enable_action_clips:
        for idx in range(1, types.action_clips_count + 1):
            specs.append(
                AutopilotShortSpec(
                    spec_id=f"ep{episode_index}_action_clip_{idx}",
                    kind="action_clip",
                    title_prefix="[Action Climax]",
                    language="original",
                    voice=None,
                    render_profile="presentation",
                    target_duration_s=types.clip_duration_s,
                    source_volume=1.0,
                    narration_volume=0.0,
                    speech_rate=1.0,
                )
            )

    # 4. Real Comedy / Gag Scene Clips (Original Audio)
    if types.enable_comedy_clips:
        for idx in range(1, types.comedy_clips_count + 1):
            specs.append(
                AutopilotShortSpec(
                    spec_id=f"ep{episode_index}_comedy_clip_{idx}",
                    kind="comedy_clip",
                    title_prefix="[Funny Scene]",
                    language="original",
                    voice=None,
                    render_profile="dialogue",
                    target_duration_s=types.clip_duration_s,
                    source_volume=1.0,
                    narration_volume=0.0,
                    speech_rate=1.0,
                )
            )

    # 5. Dialogue Punchlines (Original Audio)
    if types.enable_dialogue_punchlines:
        for idx in range(1, types.dialogue_punchlines_count + 1):
            specs.append(
                AutopilotShortSpec(
                    spec_id=f"ep{episode_index}_punchline_{idx}",
                    kind="dialogue_punchline",
                    title_prefix="[Best Quote]",
                    language="original",
                    voice=None,
                    render_profile="dialogue",
                    target_duration_s=min(30.0, types.clip_duration_s),
                    source_volume=1.0,
                    narration_volume=0.0,
                    speech_rate=1.0,
                )
            )

    return specs


def spec_to_generation_config(spec: AutopilotShortSpec) -> GenerationConfig:
    """Convert an AutopilotShortSpec into a typed GenerationConfig."""
    return GenerationConfig(
        render_profile=spec.render_profile,
        narration_voice=spec.voice,
        output_language=spec.language if spec.language != "original" else None,
        speech_rate=spec.speech_rate,
        source_audio_volume=spec.source_volume,
        narration_audio_volume=spec.narration_volume,
        captions_enabled=True,
    )
