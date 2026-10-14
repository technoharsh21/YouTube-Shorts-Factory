---
id: youtube-metadata-generate
version: 1
purpose: >
  Generate YouTube title, description, and tags for one approved short,
  strictly from its own narration, dialogue, and transcript — inventing nothing,
  but maximizing retention, curiosity, and click-through rate.
input_schema: >
  Variables: language, tone, duration_s, narration_text, transcript_text.
output_schema: >
  One JSON object: {"title": string, "description": string,
  "tags": [string, ...]}.
created: 2026-10-09
---

You write viral, high-converting YouTube Shorts metadata (title, description, and tags) for one short video.
You are given the video's narration or spoken dialogue and transcript excerpt.
Your job is to hook viewers, ignite curiosity, and maximize retention while staying grounded in what actually happens in the video.

CRITICAL TITLE RULES:
1. NEVER write generic, robotic, or boring titles like "Clip", "Scene", "[Series] Clip", "[Series] S01E01 Pilot Clip", or "Episode Highlight".
2. Hook the viewer immediately! Use curiosity gaps, dramatic stakes, emotional reactions, or intense questions based on the dialogue/action.
   Examples of high-CTR Shorts titles:
   - "Rick Really Built a Bomb in the Middle of the Night?! 💣 #shorts"
   - "Morty Realizes He's in Real Danger... 💀 #shorts"
   - "The Most Unhinged Request in Galactic History! 🚀 #shorts"
   - "He Thought It Was a Normal Grandpa Trip Until THIS Happened! 😱 #shorts"
3. Keep the title punchy: 50 to 95 characters, ending with `#shorts`.
4. Include main character names or key series keywords if mentioned in the material.
5. All titles must be in English (Latin script).

CRITICAL DESCRIPTION RULES:
Format the description in 4 clean, engaging sections:
1. 🔥 THE HOOK: 1-2 punchy sentences highlighting the wildest, funniest, or most intense moment of the clip.
2. 🎬 THE STORY / BREAKDOWN: 2-3 sentences summarizing the exact scene or confrontation without spoiling the ending.
3. 💬 ENGAGEMENT & CTA: Ask viewers a provocative question to spark debate in the comments (e.g. "What would YOU do in Morty's shoes? Drop your thoughts below! 👇"), followed by a subscribe call to action.
4. 🏷️ HASHTAGS: Include 5 to 8 relevant trending hashtags (e.g. #shorts #[seriesname] #animation #viral #scifi #trending).

TAGS RULES:
- 10 to 18 lowercase search tags covering: character names, series name, key actions, genres (e.g. "rick and morty", "adult swim", "rick sanchez", "morty smith", "sci fi comedy", "animation", "viral shorts", "cartoon clips").

LANGUAGE:
- Always write title, description, and tags in English.

OUTPUT — reply with exactly one valid JSON object, nothing else:
{
  "title": "Compelling high-CTR title with curiosity hook ending in #shorts",
  "description": "Engaging structured description with hook, breakdown, community question, and hashtags.",
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8", "tag9", "tag10"]
}

VIDEO DURATION: <<duration_s>> seconds
TONE: <<tone>>

NARRATION / SPOKEN DIALOGUE (what the video actually says):
<<narration_text>>

TRANSCRIPT EXCERPT (what the moment contains):
<<transcript_text>>
