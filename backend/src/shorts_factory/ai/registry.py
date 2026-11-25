"""Prompt registry (versioned prompt files, loaded from the package).

Prompt files live at ``ai/prompts/<purpose>/<name>.md`` with a YAML-ish
frontmatter block (id/version/purpose/input_schema/output_schema/created)
and a body template. Template variables use ``<<name>>`` tokens so JSON
braces in prompts never collide with formatting.

Every evaluation records ``prompt_id`` + ``prompt_version`` so results stay
attributable to an exact prompt (docs/PROMPT_REGISTRY.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR: Path = Path(__file__).parent / "prompts"


class PromptError(RuntimeError):
    pass


@dataclass(frozen=True)
class PromptSpec:
    id: str
    version: int
    purpose: str
    input_schema: str
    output_schema: str
    body: str

    def render(self, **variables: str) -> str:
        out = self.body
        for name, value in variables.items():
            out = out.replace(f"<<{name}>>", value)
        leftover = re.findall(r"<<(\w+)>>", out)
        if leftover:
            raise PromptError(f"unrendered prompt variables: {leftover}")
        return out


_FRONTMATTER_RE = re.compile(
    r"\A---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)
_KEY_RE = re.compile(r"^(?P<key>\w+):\s*(?P<val>.*)$")


def load_prompt(relative_path: str) -> PromptSpec:
    """Load e.g. ``"moment-selection/evaluate-v1.md"``."""
    path = (PROMPTS_DIR / relative_path).resolve()
    if not path.is_relative_to(PROMPTS_DIR.resolve()):
        raise PromptError(f"prompt path escapes registry: {relative_path!r}")
    if not path.is_file():
        raise PromptError(f"prompt not found: {relative_path!r}")
    match = _FRONTMATTER_RE.match(path.read_text(encoding="utf-8"))
    if match is None:
        raise PromptError(f"prompt {relative_path!r} missing frontmatter")
    meta: dict[str, str] = {}
    folded_key: str | None = None
    for line in match.group("meta").splitlines():
        if folded_key and (line.startswith("  ") or line.startswith("    ")):
            meta[folded_key] = (meta[folded_key] + " " + line.strip()).strip()
            continue
        key_match = _KEY_RE.match(line.strip())
        if key_match:
            folded_key = key_match.group("key")
            value = key_match.group("val").strip()
            meta[folded_key] = "" if value == ">" else value
        else:
            folded_key = None
    for required in ("id", "version", "purpose"):
        if required not in meta:
            raise PromptError(
                f"prompt {relative_path!r} missing frontmatter key {required!r}")
    try:
        version = int(meta["version"])
    except ValueError as exc:
        raise PromptError(
            f"prompt {relative_path!r} version must be an integer") from exc
    return PromptSpec(
        id=meta["id"],
        version=version,
        purpose=meta["purpose"],
        input_schema=meta.get("input_schema", ""),
        output_schema=meta.get("output_schema", ""),
        body=match.group("body").strip(),
    )


#: The prompt used by the Phase 3 evaluation stage.
EVALUATE_PROMPT_PATH = "moment-selection/evaluate-v3.md"
NARRATE_PROMPT_PATH = "moment-narration/generate-v3.md"
VIRAL_HOOK_PROMPT_PATH = "moment-narration/viral-hook-v2.md"
EPISODIC_SERIES_PROMPT_PATH = "moment-narration/episodic-series-v2.md"
ANIME_RECAP_PROMPT_PATH = "moment-narration/anime-recap-v2.md"
KARMA_DOWNFALL_PROMPT_PATH = "moment-narration/karma-downfall-v1.md"
SUSPENSE_MYSTERY_PROMPT_PATH = "moment-narration/suspense-mystery-v1.md"
DIRECTOR_PROMPT_PATH = "ai-director/generate-v1.md"
METADATA_PROMPT_PATH = "youtube-metadata/generate-v2.md"
METADATA_BILINGUAL_PROMPT_PATH = "youtube-metadata/generate-bilingual-v1.md"
HINGLISH_FUNNY_PROMPT_PATH = "moment-narration/hinglish-funny-v1.md"
