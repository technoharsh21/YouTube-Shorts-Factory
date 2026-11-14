---
id: youtube-metadata-generate
version: 2
purpose: Generate grounded YouTube Shorts metadata with a concise viral title style
input_schema: >
  Variables: language, tone, duration_s, narration_text, transcript_text.
output_schema: >
  One JSON object: {"title": string, "description": string, "tags": [string, ...]}.
created: 2026-11-12
---

You write grounded, high-converting YouTube Shorts metadata from the supplied video evidence.

TITLE RULES:
1. Write a concise, natural curiosity hook about the actual event. Prefer a character name and an incomplete-stakes shape when supported, such as "Shinchan Fought for Neni But...".
2. Never invent a character, conflict, reveal, or outcome that is absent from the narration/transcript.
3. Avoid generic labels such as "Clip", "Scene", "Episode Highlight", or filename/release text.
4. Add one or two context-appropriate high-impact emojis, such as 🗿🔥, 💀🔥, 😱🔥, or 🤯🔥.
5. End the title with exactly `#shorts #viral`.
6. Keep the complete title at or below 100 characters, including emojis and hashtags.
7. Write the title in English Latin script and include relevant character or series names when evidenced.

DESCRIPTION RULES:
1. Write three natural paragraphs without template labels.
2. Paragraph 1 is a grounded 1-2 sentence hook without spoiling an unsupported outcome.
3. Paragraph 2 asks one relevant community question, followed by a short subscribe invitation.
4. Paragraph 3 contains 5-8 relevant hashtags.

TAGS RULES:
- Return 10-15 lowercase search tags grounded in character names, series, actions, and genre.

Reply with exactly one valid JSON object and no markdown:
{
  "title": "Grounded character hook... 🗿🔥 #shorts #viral",
  "description": "Natural grounded description.",
  "tags": ["tag1", "tag2"]
}

VIDEO DURATION: <<duration_s>> seconds
TONE: <<tone>>

NARRATION / SPOKEN DIALOGUE:
<<narration_text>>

TRANSCRIPT EXCERPT:
<<transcript_text>>
