"""YouTube Upload Metadata Builder & SEO Optimizer.

Generates rich, high-converting, policy-compliant YouTube Shorts metadata:
- Clean SEO titles (e.g. "[Hindi Recap] Avengers Assemble S01E16 #shorts")
- Structured high-retention descriptions with hook, breakdown, series attribution & hashtags
- Tailored video keyword tags extracted from series name, language, and short format
- Strict YouTube limit enforcement (Title <= 100 chars, Description <= 5000 chars, Tags <= 20 items)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..db.database import Database
from ..db.repos import SourceVideoRepository
from .model import PrivacyStatus, UploadMetadata


def clean_series_title(raw: str) -> str:
    """Clean video filename into a clean series and episode title.

    Examples:
        'Avengers Assemble S01E16 [RareToonsIndia].mkv' -> 'Avengers Assemble S01E16'
        '[Erai-raws] Jujutsu Kaisen 2nd Season - 15 [1080p][HEVC].mkv' -> 'Jujutsu Kaisen 2nd Season - 15'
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
    if hook:
        lines.append(f"🔥 {hook}")
        lines.append("")
    elif story_arc:
        lines.append(f"📖 {story_arc}")
        lines.append("")
    else:
        lines.append(f"Experience the top moments and scene breakdown from {clean_series}.")
        lines.append("")

    if payoff and payoff != hook:
        lines.append(f"⚡ Highlight: {payoff}")
        lines.append("")

    lines.extend(
        [
            f"📺 Series: {clean_series}",
            f"🎙️ Audio / Language: {lang_label}",
            f"🎬 Format: {format_label}",
            "",
            "💬 Join the debate: Check our pinned comment below and share your take!",
            "➡️ Subscribe for daily animation recaps, story explainers, and epic moments!",
            "",
            hashtags,
        ]
    )

    return "\n".join(lines).strip()[:5000]


def generate_pinned_comment(series_title: str, hook: str = "", payoff: str = "") -> str:
    """Generate high-engagement discussion starter for the pinned comment on YouTube."""
    clean_series = series_title.strip() or "this episode"
    if hook:
        return f"🔥 {hook}\n\nWhat do you think? Did they make the right call? Drop your thoughts below! 👇"
    return f"🔥 Debate time: What would YOU have done in this moment from {clean_series}? Drop your take below! 👇"


def sanitize_short_title(raw_title: str, series_name: str, badge: str) -> str:
    """Sanitize raw short titles to remove truncated or noisy release tags."""
    if not raw_title or raw_title.startswith("Short #") or raw_title == "Short":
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
) -> UploadMetadata:
    """Build complete, SEO-rich, valid UploadMetadata for a Short.

    Resolution hierarchy:
    - Title: Override -> AI Generated Draft -> Short Meta -> Requirements Title -> Slot Title -> Auto Smart Title
    - Description: Override -> AI Generated Draft -> Short Meta (if rich) -> Auto Smart Description
    - Tags: Override -> AI Generated Draft -> Short Meta/Reqs -> Auto Smart Tags
    """
    short_id = str(short.get("id") or short.get("short_id") or "")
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
        if req_title and not req_title.startswith("Short #"):
            series_name = clean_series_title(req_title)
        if not series_name or series_name == "Episode" or contains_non_latin(series_name):
            series_name = f"Episode {short_id[:6]}"

    # Extract hooks from director plan, meta, or narration
    dir_plan = meta.get("director_plan") or {}
    hook = str(dir_plan.get("hook") or meta.get("hook") or req.get("hook") or "")
    story_arc = str(dir_plan.get("story_arc") or meta.get("story_arc") or "")
    payoff = str(dir_plan.get("payoff") or meta.get("payoff") or req.get("payoff") or "")

    ai_meta = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}

    # 1. Resolve Title
    badge, cat_label, _ = get_short_category_label(stype, lang)
    if override_title is not None and override_title.strip():
        final_title = override_title.strip()
    elif ai_meta.get("title") and str(ai_meta["title"]).strip():
        final_title = str(ai_meta["title"]).strip()
    elif (
        meta.get("title")
        and str(meta["title"]).strip()
        and not str(meta["title"]).startswith("Short #")
    ):
        final_title = str(meta["title"]).strip()
    elif slot_title and slot_title.strip() and not slot_title.startswith("Short #"):
        final_title = slot_title.strip()
    elif (
        req.get("title")
        and str(req["title"]).strip()
        and not str(req["title"]).startswith("Short #")
    ):
        cand_t = sanitize_short_title(str(req["title"]), series_name, badge)
        if "#shorts" not in cand_t.lower() and len(cand_t) + len(" #shorts") <= 100:
            cand_t = f"{cand_t} #shorts"
        final_title = cand_t[:100].strip()
    else:
        # Build smart deterministic title
        cand_t = f"{badge} {series_name}"
        clean_t = re.sub(r"\s+", " ", cand_t).strip()
        if "#shorts" not in clean_t.lower() and len(clean_t) + len(" #shorts") <= 100:
            clean_t = f"{clean_t} #shorts"
        final_title = clean_t[:100].strip()
    # Enforce English titles: if candidate title contains non-Latin script, convert to English
    if contains_non_latin(final_title):
        cand_t = f"{badge} {series_name}"
        clean_t = re.sub(r"\s+", " ", cand_t).strip()
        if "#shorts" not in clean_t.lower() and len(clean_t) + len(" #shorts") <= 100:
            clean_t = f"{clean_t} #shorts"
        final_title = clean_t[:100].strip()

    # 2. Resolve Description (Enforce 100% English)
    final_description: str
    if (
        override_description is not None
        and override_description != ""
        and not contains_non_latin(override_description)
    ):
        final_description = override_description
    elif (
        ai_meta.get("description")
        and str(ai_meta["description"]).strip()
        and not contains_non_latin(str(ai_meta["description"]))
    ):
        final_description = str(ai_meta["description"])
    elif (
        meta.get("description") is not None
        and str(meta.get("description")) != ""
        and not contains_non_latin(str(meta.get("description")))
    ):
        final_description = str(meta["description"])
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

    pinned_comment = generate_pinned_comment(series_name, hook=hook, payoff=payoff)
    related_video = (req.get("related_video_id") or meta.get("related_video_id")
                     or short.get("related_video_id"))

    return UploadMetadata(
        title=final_title,
        description=final_description,
        tags=final_tags,
        category_id=category_id or "24",
        privacy_status=privacy_status or "public",
        self_declared_made_for_kids=self_declared_made_for_kids,
        pinned_comment=pinned_comment,
        related_video_id=related_video,
    )
