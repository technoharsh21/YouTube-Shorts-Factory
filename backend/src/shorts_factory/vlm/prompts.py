"""VLM prompt loader — versioned prompts for vision-semantic analysis.

Loads prompts from ai/prompts/ using the same registry pattern as ai/registry.py.
Prompts are versioned so cache invalidation works when prompt content changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR: Path = Path(__file__).parent / "prompts"


class PromptError(RuntimeError):
    pass


@dataclass
class VLEvalPromptSpec:
    """Versioned prompt specification for VLM analysis."""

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
            raise PromptError(f"unrendered VLM prompt variables: {leftover}")
        return out


_FRONTMATTER_RE = re.compile(
    r"\A---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)
_KEY_RE = re.compile(r"^(?P<key>\w+):\s*(?P<val>.*)$")


def load_vlm_prompt(relative_path: str) -> VLEvalPromptSpec:
    """Load a VLM prompt, e.g. ``"vision-semantic/analyze-v1.md"``."""
    path = (PROMPTS_DIR / relative_path).resolve()
    if not path.is_relative_to(PROMPTS_DIR.resolve()):
        raise PromptError(f"prompt path escapes registry: {relative_path!r}")
    if not path.is_file():
        raise PromptError(f"prompt not found: {relative_path!r}")

    content = path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(content)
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

    return VLEvalPromptSpec(
        id=meta["id"],
        version=version,
        purpose=meta.get("purpose", ""),
        input_schema=meta.get("input_schema", ""),
        output_schema=meta.get("output_schema", ""),
        body=match.group("body").strip(),
    )


#: Default VLM analysis prompt
VISION_SEMANTIC_PROMPT = "vision-semantic/analyze-v1.md"
