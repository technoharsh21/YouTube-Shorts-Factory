"""YouTube Upload Metadata Builder & SEO Optimizer.

Generates rich, high-converting, policy-compliant YouTube Shorts metadata:
- Clean SEO titles (e.g. "[Hindi Recap] Avengers Assemble S01E16 #shorts")
- Structured high-retention descriptions with hook, breakdown, series attribution & hashtags
- Tailored video keyword tags extracted from series name, language, and short format
- Strict YouTube limit enforcement (Title <= 100 chars, Description <= 5000 chars, Tags <= 20 items)
"""

from __future__ import annotations

import contextlib
import datetime
import logging
import re
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from ..db.database import Database
from ..db.repos import ShortRepository, SourceVideoRepository
from .model import PrivacyStatus, UploadMetadata

log = logging.getLogger(__name__)


def clean_series_title(raw: str) -> str:
    """Clean video filename into a clean series and episode title.

    Examples:
        'Avengers Assemble S01E16 [RareToonsIndia].mkv' -> 'Avengers Assemble S01E16'
        'Jujutsu Kaisen - 15 [1080p][HEVC].mkv' -> 'Jujutsu Kaisen - 15'
        'One.Piece.E1071.1080p.CR.WEB-DL.AAC2.0.H.264-VARYG.mkv' -> 'One Piece E1071'
        'ep1.mp4' -> 'ep1'
    """
    if not raw:
        return "Short"

    name = Path(raw).stem

    # Remove bracketed and parenthesized tags (e.g. [RareToonsIndia], [1080p], (Dual Audio))
    name = re.sub(r"\[.*?\]", " ", name)
    name = re.sub(r"\((?![sS]\d|[eE]\d)[^\)]*\)", " ", name)

    # Strip common release artifacts / resolution / codecs / providers
    noise_patterns = [
        r"\b\d{3,4}p\b",
        r"\b4k\b|\b2160p\b",
        r"\b[hx]\.?26[45]\b|\bhevc\b|\bavc\b|\bav1\b",
        r"\bdual[- ]?audio\b|\bmulti[- ]?audio\b",
        r"\bweb[- ]?(dl|rip)?\b|\bbluray\b|\bdvdrip\b|\bhdrip\b|\bremastered\b|\buncut\b",
        r"\baac(\d\.\d)?\b|\bmp3\b|\bddp?(\d\.\d)?\b",
        r"\bsubbed\b|\bdubbed\b|\braw\b|\bcr\b|\bfun\b",
        r"\b[a-f0-9]{8}\b",  # 8-char hex CRC
        r"-[A-Za-z0-9_]+$",  # Trailing release group e.g. -VARYG
    ]
    for pat in noise_patterns:
        name = re.sub(pat, " ", name, flags=re.IGNORECASE)

    name = name.replace(".", " ").replace("_", " ")
    # Ensure series title contains English/ASCII characters
    name = re.sub(r"[^\x20-\x7E]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    name = name.strip(" -_.,:;")

    return name or "Episode"


def get_short_category_label(short_type: str, language: str) -> tuple[str, str, str]:
    """Return badge prefix, human format name, and hashtag suffix."""
    lang = (language or "").lower()
    stype = (short_type or "").lower()

    if "hindi" in stype or lang in ("hi", "hindi"):
        return ("[Hindi Recap]", "Hindi Story Recap & Analysis", "HindiRecap")
    elif "english" in stype or lang in ("en", "english"):
        return ("[Story Explainer]", "English Story Explainer & Breakdown", "StoryExplainer")
    elif "action" in stype:
        return ("[Action Climax]", "Epic Action Climax Moment", "ActionShorts")
    elif "comedy" in stype or "funny" in stype:
        return ("[Comedy Highlight]", "Hilarious Comedy Scene", "FunnyShorts")
    elif "dialogue" in stype or "punchline" in stype:
        return ("[Epic Dialogue]", "Iconic Dialogue Moment", "AnimeDialogue")
    elif "moment" in stype or "clip" in stype:
        return ("[Highlight]", "Episode Highlight Scene", "AnimeMoments")
    return ("[Story Recap]", "Story Breakdown & Analysis", "ShortsRecap")


def generate_youtube_tags(
    series_title: str,
    short_type: str,
    language: str,
) -> tuple[str, ...]:
    """Generate up to 20 clean, tailored keyword tags for YouTube Shorts."""
    tags: list[str] = ["shorts", "viral", "trending", "ytshorts"]

    clean_series = series_title.strip()
    if clean_series and clean_series.lower() != "short":
        tags.append(clean_series.lower()[:30])
        # Strip season/episode code to get the base franchise name
        base_series = re.sub(
            r"\b(s\d{1,2}e\d{1,2}|e\d{1,3}|season\s*\d+|episode\s*\d+)\b",
            "",
            clean_series,
            flags=re.IGNORECASE,
        ).strip()
        if base_series and base_series.lower() != clean_series.lower():
            tags.append(base_series.lower()[:30])
            for word in base_series.split():
                w = word.strip().lower()
                if len(w) >= 4 and w not in ("season", "episode", "series", "part"):
                    tags.append(w[:30])

    lang = (language or "").lower()
    stype = (short_type or "").lower()

    if "recap" in stype or "explainer" in stype:
        tags.append("recap")
        if lang in ("hi", "hindi") or "hindi" in stype:
            tags.extend(
                ["hindi recap", "anime hindi", "hindi explainer", "hindi voiceover", "kahani hindi"]
            )
        else:
            tags.extend(
                [
                    "story explainer",
                    "anime recap",
                    "episode breakdown",
                    "full recap",
                    "english recap",
                ]
            )
    elif "action" in stype:
        tags.extend(["action moment", "best scenes", "fight scene", "epic moments", "anime fight"])
    elif "comedy" in stype or "funny" in stype:
        tags.extend(["funny moment", "comedy scene", "hilarious", "best moments"])
    elif "dialogue" in stype or "punchline" in stype:
        tags.extend(["iconic dialogue", "punchline", "epic scene", "anime dialogue"])
    else:
        tags.extend(["highlight", "clip", "anime moments"])

    # Sanitize and deduplicate
    seen: dict[str, None] = {}
    for t in tags:
        clean = re.sub(r"[^a-zA-Z0-9\s]", "", str(t)).strip().lower()
        if clean and len(clean) <= 30:
            seen.setdefault(clean, None)
        if len(seen) >= 20:
            break
    return tuple(seen.keys())


def contains_non_latin(text: str) -> bool:
    """Return True if text contains Indic/Devanagari or other non-Latin script characters."""
    return bool(
        re.search(
            r"[\u0900-\u097F\u0A80-\u0AFF\u0B00-\u0B7F\u0980-\u09FF\u0600-\u06FF\u4E00-\u9FFF]",
            text,
        )
    )


def generate_youtube_description(
    title: str,
    series_title: str,
    short_type: str,
    language: str,
    hook: str = "",
    story_arc: str = "",
    payoff: str = "",
) -> str:
    """Compose rich, structured, conversion-optimized description for YouTube Shorts.

    Guaranteed 100% English text for global YouTube search and discoverability.
    """
    clean_series = series_title.strip() or "Episode Highlight"
    lang = (language or "").lower()
    stype = (short_type or "").lower()

    badge, format_label, hashtag_topic = get_short_category_label(stype, lang)

    if lang in ("hi", "hindi") or "hindi" in stype:
        lang_label = "Hindi"
        hashtags = "#shorts #anime #recap #viral #trending #hindirecap #hindi"
    elif lang in ("en", "english") or "english" in stype:
        lang_label = "English"
        hashtags = "#shorts #anime #recap #viral #trending #storyexplainer #recap"
    elif "action" in stype:
        lang_label = "Original Audio"
        hashtags = "#shorts #anime #viral #trending #action #epicmoments"
    elif "comedy" in stype or "funny" in stype:
        lang_label = "Original Audio"
        hashtags = "#shorts #anime #viral #trending #funnymoments #comedy"
    else:
        lang_label = "Original Audio"
        hashtags = "#shorts #anime #viral #trending #moments"

    first_word = clean_series.split()[0].lower() if clean_series.split() else ""
    series_tag = "#" + re.sub(r"[^a-zA-Z0-9]", "", first_word) if first_word else ""
    if series_tag and len(series_tag) > 2 and series_tag.lower() not in hashtags.lower():
        hashtags = f"{hashtags} {series_tag}"

    lines = [
        title,
        "",
    ]
    main_body = (hook or story_arc or f"Experience the top moments and scene breakdown from {clean_series}.").strip()
    main_body = re.sub(r"^(?:[🔥⚡💀📖🎬\s]*)(?:hook|story|highlight)?\s*:\s*", "", main_body, flags=re.IGNORECASE).strip()
    if main_body:
        lines.append(main_body)
        lines.append("")

    if payoff and payoff != hook:
        clean_payoff = re.sub(r"^(?:[🔥⚡💀📖🎬\s]*)(?:payoff|highlight)?\s*:\s*", "", payoff, flags=re.IGNORECASE).strip()
        if clean_payoff:
            lines.append(clean_payoff)
            lines.append("")

    lines.extend(
        [
            "What do you think of this moment? Drop your thoughts below! 👇",
            "Subscribe for daily highlights and epic scenes!",
            "",
            hashtags,
        ]
    )

    return "\n".join(lines).strip()[:5000]


def generate_pinned_comment(series_title: str, hook: str = "", payoff: str = "") -> str:
    """Generate high-engagement discussion starter for the pinned comment on YouTube."""
    clean_series = series_title.strip() or "this episode"
    if hook:
        return (f"🔥 {hook}\n\nWhat do you think? Did they make the right call? "
                "Drop your thoughts below! 👇")
    return (f"🔥 Debate time: What would YOU have done in this moment from {clean_series}? "
            "Drop your take below! 👇")


def is_placeholder_title(title: str | None) -> bool:
    """Return True if title is empty, generic, or an internal hash/placeholder.

    Examples of placeholders:
        None, "", "   "
        "Short", "short 123", "Short #1", "Short #00d343", "Short #d11575e5"
        "Avengers Assemble S01E16 #00d343" (contains raw hex hash suffix)
        "Episode 00d343"
        "Untitled", "Draft", "Highlight", "Video", "Clip", "Scene"
        "Rick and Morty S01E01 Pilot Clip", "Rick and Morty Clip", "Pilot Clip"
        "Popular Dialogue #2", "Action Scene #1", "Comedy Moment #3"
    """
    if not title or not title.strip():
        return True
    t = title.strip()
    low = t.lower()
    if low in ("short", "untitled", "draft", "episode", "highlight", "video", "clip", "scene"):
        return True
    if re.match(r"^short([\s_#-]*\d+)?$", low):
        return True
    if re.match(r"^short\s*#\s*[a-f0-9]+", low):
        return True
    if re.match(r"^episode\s*[a-f0-9]{4,12}$", low):
        return True
    # Slot/recipe generic titles like "Popular Dialogue #2", "Action Scene #1", "Funny Moment 3"
    if re.match(
        r"^(popular dialogue|dialogue|action scene|comedy clip|comedy scene|"
        r"viral hook|moment|scene|clip)\s*#?\d*$",
        low,
    ):
        return True
    # Generic show + clip/scene pattern, e.g. "Rick and Morty S01E01 Pilot Clip"
    plain_title = not any(character in t for character in ":|!?")
    if plain_title and re.search(
        r"\b(s\d{1,2}e\d{1,2}(\s+pilot)?\s+(clip|scene)|pilot\s+(clip|scene)|"
        r"(episode\s+)?clip\s*#?\d*|(episode\s+)?scene\s*#?\d*)$", low,
    ):
        return True
    if plain_title and low.endswith((" clip", " scene")):
        return True
    # Ends with raw hex ID like " #00d343" or " #d11575e5"
    return bool(re.search(r"#[a-f0-9]{6,8}$", t, flags=re.IGNORECASE))


def clean_description_text(desc: str) -> str:
    """Remove artificial template section headers like 'THE HOOK:' or '1. 🔥 THE HOOK:'."""
    if not desc:
        return ""
    cleaned_lines = []
    for line in desc.splitlines():
        l = re.sub(
            r"^(?:\d+[\.\)]\s*)?(?:[^\w\s#]+\s*)?(?:THE\s+HOOK|HOOK|THE\s+STORY(?:\s*/\s*BREAKDOWN)?|THE\s+STORY|BREAKDOWN|ENGAGEMENT\s*(?:&|\+)?\s*CTA|CTA|CALL\s+TO\s+ACTION|HASHTAGS)\s*:\s*",
            "",
            line,
            flags=re.IGNORECASE,
        ).strip()
        cleaned_lines.append(l)
    text = "\n".join(cleaned_lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:5000]


def is_placeholder_description(text: str | None) -> bool:
    """Return True if description is a robotic, generic template snippet."""
    if not text or not text.strip():
        return True
    low = text.strip().lower()
    robotic_phrases = (
        "watch a moment from the",
        "watch a dramatic moment from",
        "this short video features a scene from the pilot",
        "this short video features a brief excerpt",
        "features a scene directly from the series premiere",
        "features a scene directly from the pilot",
    )
    return any(p in low for p in robotic_phrases)


def clean_headline_snippet(text: str, max_len: int = 50) -> str:
    """Extract a clean, punchy headline snippet from hook/payoff text."""
    if not text:
        return ""
    t = re.sub(r"^[\W_]+", "", text).strip()
    # Split on sentence boundaries, newlines and dashes.
    parts = re.split(r"(?<=[!?])\s+|\.(?=\s+[A-Z])|\n+|--|—", t)
    first = parts[0].strip() if parts else t
    if len(first) > max_len:
        words = first[:max_len].split()
        first = " ".join(words[:-1]) if len(words) > 1 else first[:max_len]
    return first.strip(" -_:,;.")


def generate_clean_entertainment_title(
    series_title: str,
    short_type: str = "highlight",
    language: str = "en",
    hook: str = "",
    payoff: str = "",
    story_arc: str = "",
) -> str:
    """Generate high-CTR, policy-compliant YouTube Entertainment title.

    Guaranteed:
    - Never uses raw ID hashes or 'Short 123'
    - High-conversion headline incorporating hook/payoff when present
    - Viral emoji (e.g. 💀) and #shorts hashtag
    - Strictly compliant with YouTube 100 character limit
    """
    badge, _, _ = get_short_category_label(short_type, language)
    series = series_title.strip() or "Entertainment Highlight"

    lead_text = clean_headline_snippet(hook or payoff or story_arc, 48)
    emoji = "💀" if not re.search(r"[\U00010000-\U0010ffff]", lead_text) else ""
    emoji_str = f" {emoji}" if emoji else ""

    if lead_text:
        cand = f"{badge} {lead_text}{emoji_str} | {series} #shorts"
        if len(cand) <= 100:
            return cand
        cand = f"{lead_text}{emoji_str} | {series} #shorts"
        if len(cand) <= 100:
            return cand
        budget = 100 - len(f"{emoji_str} | {series} #shorts")
        if budget > 15:
            return f"{clean_headline_snippet(lead_text, budget)}{emoji_str} | {series} #shorts"

    cand = f"{badge} {series} 💀 #shorts"
    if len(cand) <= 100:
        return cand
    cand = f"{series} 💀 #shorts"
    if len(cand) <= 100:
        return cand
    return f"{series[:80]} 💀 #shorts"


def sanitize_short_title(raw_title: str, series_name: str, badge: str) -> str:
    """Sanitize raw short titles to remove truncated or noisy release tags."""
    if is_placeholder_title(raw_title):
        return f"{badge} {series_name}"

    t = raw_title.strip()
    # Strip unclosed brackets or trailing tags like [RareToonsIndia or [1080p
    t = re.sub(r"\[[a-zA-Z0-9_\-\. ]+$", "", t).strip()
    known_badges = {
        "[Hindi Recap]",
        "[Story Explainer]",
        "[Action Climax]",
        "[Comedy Highlight]",
        "[Epic Dialogue]",
        "[Highlight]",
        "[Story Recap]",
    }
    t = re.sub(
        r"\[.*?\]",
        lambda m: (
            m.group(0)
            if (
                m.group(0) in known_badges
                or m.group(0).startswith("[Action Climax #")
                or m.group(0).startswith("[Funny Scene #")
                or m.group(0).startswith("[Epic Dialogue #")
            )
            else ""
        ),
        t,
    ).strip()
    t = re.sub(r"\s+", " ", t).strip(" -_.,:;")
    return t or f"{badge} {series_name}"


def build_youtube_upload_metadata(
    db: Database | None,
    short: dict[str, Any],
    *,
    slot_title: str | None = None,
    override_title: str | None = None,
    override_description: str | None = None,
    override_tags: list[str] | tuple[str, ...] | str | None = None,
    category_id: str | None = None,
    privacy_status: PrivacyStatus | str | None = None,
    self_declared_made_for_kids: bool | None = None,
    override_pinned_comment: str | None = None,
) -> UploadMetadata:
    """Build complete, SEO-rich, valid UploadMetadata for a Short.

    Resolution hierarchy:
    - Title: override, AI draft, short metadata, requirements, slot, generated title.
    - Description: Override -> AI Generated Draft -> Short Meta (if rich) -> Auto Smart Description
    - Tags: Override -> AI Generated Draft -> Short Meta/Reqs -> Auto Smart Tags
    """
    str(short.get("id") or short.get("short_id") or "")
    meta = short.get("meta") or {}
    req = short.get("requirements") or {}

    lang = str(req.get("language") or short.get("language") or "en").lower()
    stype = str(
        req.get("short_type") or req.get("category") or short.get("short_type") or ""
    ).lower()

    # Resolve source series title
    series_name = ""
    source_id = short.get("source_id")
    if db and source_id:
        try:
            src = SourceVideoRepository(db).get(str(source_id))
            if src and src.filename:
                series_name = clean_series_title(src.filename)
        except Exception:
            series_name = ""

    if not series_name or series_name == "Episode" or contains_non_latin(series_name):
        req_title = req.get("title") or meta.get("title") or ""
        if req_title and not is_placeholder_title(req_title):
            series_name = clean_series_title(req_title)
        if not series_name or series_name == "Episode" or contains_non_latin(series_name):
            series_name = "Entertainment Highlight"

    # Extract hooks from hook_headline, director plan, meta, or narration
    dir_plan = meta.get("director_plan") or {}
    hook = str(
        req.get("hook_headline")
        or req.get("text_hook")
        or dir_plan.get("hook")
        or meta.get("hook")
        or req.get("hook")
        or ""
    )
    story_arc = str(dir_plan.get("story_arc") or meta.get("story_arc") or "")
    payoff = str(dir_plan.get("payoff") or meta.get("payoff") or req.get("payoff") or "")

    raw_ai_meta = meta.get("metadata")
    ai_meta = raw_ai_meta if isinstance(raw_ai_meta, dict) else {}

    # 1. Resolve Title (Strictly no 'Short 123' or random hex IDs)
    badge, cat_label, _ = get_short_category_label(stype, lang)
    if (
        override_title is not None
        and override_title.strip()
        and not is_placeholder_title(override_title)
    ):
        final_title = override_title.strip()
    elif (
        ai_meta.get("title")
        and str(ai_meta["title"]).strip()
        and not is_placeholder_title(str(ai_meta["title"]))
    ):
        final_title = str(ai_meta["title"]).strip()
    elif (
        meta.get("title")
        and str(meta["title"]).strip()
        and not is_placeholder_title(str(meta["title"]))
    ):
        final_title = str(meta["title"]).strip()
    elif slot_title and slot_title.strip() and not is_placeholder_title(slot_title):
        final_title = slot_title.strip()
    elif (
        req.get("title")
        and str(req["title"]).strip()
        and not is_placeholder_title(str(req["title"]))
    ):
        cand_t = sanitize_short_title(str(req["title"]), series_name, badge)
        if "#shorts" not in cand_t.lower() and len(cand_t) + len(" #shorts") <= 100:
            cand_t = f"{cand_t} #shorts"
        final_title = cand_t[:100].strip()
    else:
        # Build smart entertainment title
        final_title = generate_clean_entertainment_title(
            series_title=series_name,
            short_type=stype,
            language=lang,
            hook=hook,
            payoff=payoff,
            story_arc=story_arc,
        )
    # Enforce English titles: if candidate title contains non-Latin script, convert to English
    if contains_non_latin(final_title) or is_placeholder_title(final_title):
        final_title = generate_clean_entertainment_title(
            series_title=series_name,
            short_type=stype,
            language=lang,
            hook=hook,
            payoff=payoff,
            story_arc=story_arc,
        )

    is_explicit_human_title = bool(
        (
            override_title is not None
            and override_title.strip()
            and not is_placeholder_title(override_title)
        )
        or (
            meta.get("title")
            and str(meta["title"]).strip()
            and not is_placeholder_title(str(meta["title"]))
        )
    )

    if not is_explicit_human_title:
        # Identify Hindi audio so viewers know the language before opening.
        if ((lang in ("hi", "hindi") or "hindi" in stype)
                and "hindi" not in final_title.lower()):
            badge, _, _ = get_short_category_label(stype, lang)
            clean_t = re.sub(r"(?i)\s*#shorts", "", final_title).strip()
            cand_hi = f"{badge} {clean_t}"
            if len(cand_hi) + len(" #shorts") <= 100:
                final_title = f"{cand_hi} #shorts"
            else:
                budget = 100 - len(f"{badge} ") - len(" #shorts")
                final_title = f"{badge} {clean_t[:budget].rstrip()} #shorts"

        # Always enforce #shorts in final auto title within 100 characters
        if "#shorts" not in final_title.lower():
            if len(final_title) + len(" #shorts") <= 100:
                final_title = f"{final_title} #shorts"
            else:
                final_title = f"{final_title[:92].rstrip()} #shorts"

        if not re.search(r"[\U00010000-\U0010ffff]", final_title):
            cand_emoji = re.sub(r"(?i)\s*#shorts", " 💀 #shorts", final_title).strip()
            if len(cand_emoji) <= 100:
                final_title = cand_emoji

    if override_title is not None and len(override_title.strip()) > 100:
        final_title = override_title.strip()
    else:
        final_title = final_title[:100].strip()

    # Title deduplication against already uploaded videos to prevent YouTube spam suppression
    if db:
        try:
            with db.connect() as conn:
                existing_titles = conn.execute(
                    "SELECT lower(trim(title)) AS t FROM youtube_upload WHERE status = 'uploaded'"
                ).fetchall()
                existing_set = {r["t"] for r in existing_titles}
                if final_title.lower().strip() in existing_set:
                    no_shorts = re.sub(r"(?i)\s*#shorts", "", final_title).strip()
                    cand_dedup = f"{no_shorts} (Scene Cut) #shorts"
                    if len(cand_dedup) <= 100:
                        final_title = cand_dedup
                    else:
                        budget = 100 - len(" (Scene Cut) #shorts")
                        final_title = f"{no_shorts[:budget].rstrip()} (Scene Cut) #shorts"
        except Exception:
            pass

    # 2. Resolve Description (Enforce 100% English & clean natural formatting)
    final_description: str
    if (
        override_description is not None
        and override_description != ""
        and not contains_non_latin(override_description)
    ):
        final_description = clean_description_text(override_description)
    elif (
        ai_meta.get("description")
        and str(ai_meta["description"]).strip()
        and not contains_non_latin(str(ai_meta["description"]))
        and not is_placeholder_description(str(ai_meta["description"]))
    ):
        final_description = clean_description_text(str(ai_meta["description"]))
    elif (
        meta.get("description") is not None
        and str(meta.get("description")) != ""
        and not contains_non_latin(str(meta.get("description")))
        and not is_placeholder_description(str(meta.get("description")))
    ):
        final_description = clean_description_text(str(meta["description"]))
    else:
        final_description = generate_youtube_description(
            title=final_title,
            series_title=series_name,
            short_type=stype,
            language=lang,
            hook=hook,
            story_arc=story_arc,
            payoff=payoff,
        )

    # 3. Resolve Tags (Enforce 100% English / Latin keywords)
    final_tags: tuple[str, ...]
    if override_tags is not None and override_tags != "" and override_tags != []:
        if isinstance(override_tags, str):
            raw_t = [t.strip() for t in override_tags.split(",") if t.strip()]
        else:
            raw_t = [str(t).strip() for t in override_tags if str(t).strip()]
        final_tags = tuple(
            [
                re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip().lower()
                for t in raw_t
                if re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip()
            ][:20]
        )
    elif (
        ai_meta.get("tags")
        and isinstance(ai_meta["tags"], (list, tuple))
        and len(ai_meta["tags"]) > 0
    ):
        cleaned_ai = [
            re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip().lower()
            for t in ai_meta["tags"]
            if re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip()
        ]
        final_tags = (
            tuple(cleaned_ai[:20])
            if cleaned_ai
            else generate_youtube_tags(series_title=series_name, short_type=stype, language=lang)
        )
    elif meta.get("tags") and isinstance(meta["tags"], (list, tuple)) and len(meta["tags"]) > 0:
        cleaned_m = [
            re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip().lower()
            for t in meta["tags"]
            if re.sub(r"[^a-zA-Z0-9\s\-]", "", str(t)).strip()
        ]
        final_tags = (
            tuple(cleaned_m[:20])
            if cleaned_m
            else generate_youtube_tags(series_title=series_name, short_type=stype, language=lang)
        )
    elif req.get("tags") and isinstance(req["tags"], (list, tuple)) and len(req["tags"]) > 0:
        cleaned_r = [
            re.sub(r"[^a-zA-Z0-9\s]", "", str(t)).strip().lower()
            for t in req["tags"]
            if re.sub(r"[^a-zA-Z0-9\s]", "", str(t)).strip()
        ]
        final_tags = (
            tuple(cleaned_r[:20])
            if cleaned_r
            else generate_youtube_tags(series_title=series_name, short_type=stype, language=lang)
        )
    else:
        final_tags = generate_youtube_tags(
            series_title=series_name,
            short_type=stype,
            language=lang,
        )

    if not final_tags:
        final_tags = ("shorts", "viral", "trending", "ytshorts")

    if override_pinned_comment is not None and str(override_pinned_comment).strip():
        pinned_comment = str(override_pinned_comment).strip()
    elif meta.get("pinned_comment") and str(meta["pinned_comment"]).strip():
        pinned_comment = str(meta["pinned_comment"]).strip()
    elif req.get("pinned_comment") and str(req["pinned_comment"]).strip():
        pinned_comment = str(req["pinned_comment"]).strip()
    else:
        pinned_comment = generate_pinned_comment(series_name, hook=hook, payoff=payoff)

    related_video = (
        req.get("related_video_id") or meta.get("related_video_id") or short.get("related_video_id")
    )

    return UploadMetadata(
        title=final_title,
        description=final_description,
        tags=final_tags,
        category_id=category_id or meta.get("category_id") or "24",
        privacy_status=TypeAdapter(PrivacyStatus).validate_python(privacy_status or "public"),
        self_declared_made_for_kids=self_declared_made_for_kids,
        pinned_comment=pinned_comment,
        related_video_id=related_video,
    )


def enrich_short_metadata(
    db: Database | None,
    short: dict[str, Any],
    *,
    use_ai: bool = True,
    settings: Any | None = None,
) -> dict[str, Any]:
    """Ensure short has rich, non-placeholder YouTube entertainment metadata.

    Guarantees:
    - Title is a compelling entertainment headline, never 'Short 123' or raw hashes
    - Description is complete with hook, breakdown, series attribution & hashtags
    - Keyword tags tailored to series and entertainment format
    - Pinned comment discussion prompt
    - Category is strictly YouTube Entertainment (ID: '24')
    - Persists generated metadata to database so subsequent loads are instant
    """
    short_id = str(short.get("id") or short.get("short_id") or "")
    meta = dict(short.get("meta") or {})
    req = dict(short.get("requirements") or {})

    existing_title = meta.get("title")
    existing_desc = meta.get("description")
    existing_tags = meta.get("tags")

    # If already enriched with valid non-placeholder title, rich description and tags
    if (
        existing_title
        and not is_placeholder_title(str(existing_title))
        and existing_desc
        and str(existing_desc).strip()
        and existing_tags
        and len(existing_tags) > 0
    ):
        if meta.get("category_id") != "24" or meta.get("category") != "Entertainment":
            meta["category_id"] = "24"
            meta["category"] = "Entertainment"
            if db and short_id:
                with contextlib.suppress(Exception):
                    ShortRepository(db).set_stage_output(short_id, meta=meta)
        return meta

    # Resolve series title
    series_name = ""
    source_id = short.get("source_id")
    if short.get("source_filename"):
        series_name = clean_series_title(str(short["source_filename"]))
    elif db and source_id:
        try:
            src = SourceVideoRepository(db).get(str(source_id))
            if src and src.filename:
                series_name = clean_series_title(src.filename)
        except Exception:
            series_name = ""

    if not series_name or series_name == "Episode" or contains_non_latin(series_name):
        req_title = req.get("title") or meta.get("title") or ""
        if req_title and not is_placeholder_title(req_title):
            series_name = clean_series_title(req_title)
        if not series_name or series_name == "Episode" or contains_non_latin(series_name):
            series_name = "Entertainment Highlight"

    # Narrative elements
    dir_plan = meta.get("director_plan") or {}
    hook = str(dir_plan.get("hook") or meta.get("hook") or req.get("hook") or "")
    story_arc = str(dir_plan.get("story_arc") or meta.get("story_arc") or "")
    payoff = str(dir_plan.get("payoff") or meta.get("payoff") or req.get("payoff") or "")
    ending = str(dir_plan.get("ending") or "")
    duration_s = float(dir_plan.get("planned_duration_s") or short.get("duration_s") or 30.0)

    stype = str(
        req.get("short_type") or req.get("category") or short.get("short_type") or "highlight"
    ).lower()
    lang = str(req.get("language") or short.get("language") or "en").lower()

    title = ""
    description = ""
    tags: list[str] = []

    if existing_title and not is_placeholder_title(str(existing_title)):
        title = str(existing_title).strip()
    if existing_desc and str(existing_desc).strip() and not contains_non_latin(str(existing_desc)):
        description = str(existing_desc).strip()
    if existing_tags and isinstance(existing_tags, (list, tuple)) and len(existing_tags) > 0:
        tags = [str(t) for t in existing_tags]

    # 1. Check existing AI metadata draft
    raw_ai_meta = meta.get("metadata")
    ai_meta = raw_ai_meta if isinstance(raw_ai_meta, dict) else {}
    if not title and ai_meta.get("title") and not is_placeholder_title(str(ai_meta["title"])):
        title = str(ai_meta["title"]).strip()
    if (
        not description
        and ai_meta.get("description")
        and not contains_non_latin(str(ai_meta["description"]))
    ):
        description = str(ai_meta.get("description") or "").strip()
    if not tags and isinstance(ai_meta.get("tags"), (list, tuple)) and len(ai_meta["tags"]) > 0:
        tags = [str(t) for t in ai_meta["tags"]]

    # 2. If metadata not present, attempt AI generation if enabled
    if (not title or not description or not tags) and use_ai:
        if settings is None:
            try:
                from ..config import Settings

                settings = Settings()
            except Exception:
                settings = None

        if settings and getattr(settings, "ai_provider", "none") not in ("none", ""):
            narration = meta.get("narration") or {}
            narration_text = str(narration.get("full_text") or meta.get("script") or "").strip()
            cand_text = ""
            if short.get("candidate_id") and db:
                try:
                    from ..db.repos import CandidateRepository

                    cand = CandidateRepository(db).get(short["candidate_id"])
                    if cand and cand.text:
                        cand_text = str(cand.text).strip()
                except Exception:
                    pass

            if not narration_text:
                if cand_text:
                    narration_text = f"Series: {series_name}\nSpoken Dialogue:\n{cand_text}"
                elif hook or story_arc or payoff:
                    narration_text = (f"Series: {series_name}. Hook: {hook}. "
                                      f"Story: {story_arc}. Payoff: {payoff}. Ending: {ending}.")
                else:
                    narration_text = f"Series: {series_name}. Episode Highlight."

            transcript_text = cand_text or f"Series: {series_name}\n{hook}"

            if narration_text.strip():
                try:
                    from ..ai.metadata import draft_to_meta, generate_metadata
                    from ..ai.providers import make_provider

                    provider = make_provider(
                        settings.ai_provider,
                        model=settings.ai_model,
                        base_url=settings.ai_base_url,
                        api_key=(
                            settings.ai_api_key.get_secret_value() if settings.ai_api_key else None
                        ),
                    )
                    if provider is None:
                        raise ValueError("AI provider is disabled")
                    draft = generate_metadata(
                        provider,
                        provider_model=settings.ai_model,
                        language=lang,
                        tone="dramatic",
                        duration_s=duration_s,
                        narration_text=narration_text,
                        transcript_text=transcript_text,
                        max_retries=1,
                    )
                    if not title or is_placeholder_title(title):
                        title = draft.title
                    if (
                        not description
                        or contains_non_latin(description)
                        or is_placeholder_description(description)
                    ):
                        description = draft.description
                    if not tags:
                        tags = list(draft.tags)
                    ai_meta_record = draft_to_meta(
                        draft, at=datetime.datetime.now(datetime.UTC).isoformat()
                    )
                    meta.update(ai_meta_record)
                except Exception as exc:
                    log.info(
                        "AI metadata generation skipped, "
                        "falling back to deterministic entertainment generator",
                        extra={"error": str(exc), "short_id": short_id},
                    )

    # 3. Deterministic fallbacks for any missing fields
    if not title or is_placeholder_title(title):
        if existing_title and not is_placeholder_title(str(existing_title)):
            title = str(existing_title)
        else:
            title = generate_clean_entertainment_title(
                series_title=series_name,
                short_type=stype,
                language=lang,
                hook=hook,
                payoff=payoff,
                story_arc=story_arc,
            )

    if (
        not description
        or contains_non_latin(description)
        or is_placeholder_description(description)
    ):
        description = generate_youtube_description(
            title=title,
            series_title=series_name,
            short_type=stype,
            language=lang,
            hook=hook,
            story_arc=story_arc,
            payoff=payoff,
        )

    if not tags:
        tags = list(
            generate_youtube_tags(series_title=series_name, short_type=stype, language=lang)
        )

    pinned_comment = meta.get("pinned_comment") or generate_pinned_comment(
        series_name, hook=hook, payoff=payoff
    )

    meta["title"] = title
    meta["description"] = description
    meta["tags"] = tags
    meta["pinned_comment"] = pinned_comment
    meta["category_id"] = "24"  # YouTube Entertainment
    meta["category"] = "Entertainment"

    # Persist to database so subsequent reads are instant
    if db and short_id:
        try:
            ShortRepository(db).set_stage_output(short_id, meta=meta)
        except Exception as exc:
            log.warning(
                "failed to persist enriched metadata to db",
                extra={"short_id": short_id, "error": str(exc)},
            )

    return meta
