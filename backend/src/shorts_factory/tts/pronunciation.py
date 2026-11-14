"""Non-cascading, Unicode-aware TTS-only pronunciation substitutions."""

from __future__ import annotations

import re
import unicodedata

from ..narration.model import NarrationScript, count_words


def apply_pronunciations(text: str, rules: dict[str, str]) -> str:
    if not rules:
        return text
    names = sorted(rules, key=lambda name: (-len(name), name.casefold()))
    lookup = {name.casefold(): rules[name] for name in names}
    pattern = re.compile("|".join(re.escape(name) for name in names), re.IGNORECASE)

    def word_character(char: str) -> bool:
        return char == "_" or unicodedata.category(char)[0] in "LMN"

    def replace(match: re.Match[str]) -> str:
        if ((match.start() > 0 and word_character(text[match.start() - 1]))
                or (match.end() < len(text) and word_character(text[match.end()]))):
            return match.group()
        return lookup.get(match.group().casefold(), match.group())

    return pattern.sub(replace, text)


def speech_script(script: NarrationScript, rules: dict[str, str]) -> NarrationScript:
    """Create a validated TTS-only copy; never mutate the stored script."""
    if not rules or script.narration_disabled:
        return script
    segments = []
    for segment in script.segments:
        spoken = apply_pronunciations(segment.text, rules)
        segments.append(segment.model_copy(
            update={"text": spoken, "word_count": count_words(spoken)}))
    text = " ".join(segment.text for segment in segments)
    return NarrationScript.model_validate({
        **script.model_dump(), "segments": segments, "full_text": text,
        "word_count": sum(segment.word_count for segment in segments),
    })
