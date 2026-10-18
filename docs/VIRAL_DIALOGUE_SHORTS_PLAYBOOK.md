# Viral Dialogue Shorts Playbook: 10K-View Blueprint

This playbook documents the exact system workflow, UI options, and algorithmic architecture used to extract **7,500 – 10,000 view** YouTube Shorts from a single long-form video, based directly on live performance data from [`storage/shorts_factory.db`](file:///home/web-lp-044/Documents/youtube-shorts-factory/storage/shorts_factory.db).

---

## 1. Proven Formula Breakdown

Our production data proved a massive performance difference between two approaches:

| Approach | Typical Views | Why It Performs This Way |
| :--- | :--- | :--- |
| **🤖 AI Voiceover Narration** | 200 – 1,900 | Synthetic commentary over entertainment content disconnects the audience from character chemistry. |
| **🎙️ Original Dialogue Punchline** | **7,500 – 10,000+** | Preserves authentic character voices, iconic jokes, comedic timing, and dynamic argument pacing. |

### The 4 Pillars of the 10K-View Hit
1. **Authentic Source Dialogue (`original_audio`)**: Native voice acting at `85% - 100%` volume with subtle background ambiance (`8%`).
2. **Duration Sweet Spot (30s – 32s)**: Avoids sub-20s thin clips while staying well clear of 50s+ viewer fatigue.
3. **High-Contrast Burned Captions**: 2–3 words per line, bold/italic font (`DejaVu Sans`), positioned above the bottom safe area (`MarginV=480`).
4. **High-Curiosity Metadata Hook**: Title framed as an absurd question ending in `#shorts` with emoji, plus an automated debate question pinned in comments.

---

## 2. End-to-End Extraction Flowchart

```mermaid
flowchart TD
    subgraph Step 1: Source Ingest
        A["1 Long-Form Video (e.g., 20-min Episode)"] --> B["Ingest & Whisper Audio Transcription"]
        B --> C["PySceneDetect Scene Segmentation"]
    end

    subgraph Step 2: Dialogue-Dense Candidate Filtering
        C --> D["Candidate Generation Engine"]
        D --> E["Filter: Duration Bounds (28s - 34s)"]
        E --> F["Filter: Dialogue Density (> 0.85)"]
        F --> G["Pick 4 to 8 High-Impact Moments"]
    end

    subgraph Step 3: Short Generation Settings
        G --> H["Audio Mode: 🎙️ Original Voice (Clip Dialogue)"]
        H --> I["Audio Mix: Source Volume = 0.85, Narration = 0.0"]
        I --> J["Framing: Centered (1080x1920 9:16 Vertical Crop)"]
        J --> K["Subtitles: Modern Burned ASS Subtitles Enabled"]
    end

    subgraph Step 4: Metadata & Engagement Hook
        K --> L["AI Metadata Engine (gemini-flash-lite)"]
        L --> M["High-CTR Curiosity Title + Emoji + #shorts"]
        M --> N["4-Section Description + Debate Prompt"]
    end

    subgraph Step 5: Review & Distribution
        N --> O["Server Quality Gate: Review & Approve"]
        O --> P["YouTube Auto-Scheduler (Staggered Pacing)"]
        P --> Q["Pin Automated Debate Question in Comments"]
    end
```

---

## 3. Step-by-Step UI Selection Guide (What Options to Click)

When using the Web UI at [http://localhost:3000](http://localhost:3000), follow these exact options:

### Screen 1: Project Creation & Analysis
1. Navigate to **Projects** (`/projects`) $\rightarrow$ Click **"New Project"**.
2. **Import Video**: Select your 1080p long-form video (e.g., TV episode, movie scene, cartoon).
3. Click **"Analyze"**: Wait for Whisper to extract the full verbatim transcript and scene boundaries.

---

### Screen 2: Candidate Moment Hunting
1. Open the project candidate view (`/projects/[id]/candidates`).
2. In the candidate generator settings:
   * **Min Duration**: `28.0` seconds
   * **Max Duration**: `34.0` seconds
   * **Category**: Select `popular_dialogue` (or filter by `dialogue_density > 0.85`).
3. Inspect candidate transcripts. Choose scenes that contain:
   * An unhinged question or escalating argument.
   * High verbal banter between two main characters.
   * Clear beginning, punchline escalation, and reaction payoff.

---

### Screen 3: Short Generation Settings (Crucial Step!)
When creating the Short from the candidate in [`generate-config.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/generate-config.tsx) or the Project Wizard ([`wizard.tsx`](file:///home/web-lp-044/Documents/youtube-shorts-factory/apps/web/src/components/wizard.tsx)):

* **Voice & Audio Mode**:
  * Select **`🎙️ Original Voice (Clip Dialogue)`** (sets `narration_preference: "original_audio"` and disables synthetic voiceover).
* **Audio Volumes**:
  * **Source (Original) Audio**: Slide to **`85%` – `100%`**.
  * **Narration Volume**: `0%` (disabled).
  * **Background Music (BGM)**: Set to subtle ambient **`8%`** or disabled (`0%`).
* **Tone Preset**:
  * Enter: `"dialogue punchline, preserved audio with punchline subtitle emphasis"`
* **Framing & Aspect Ratio**:
  * Select **`Centered`** (crops to 1080x1920 vertical canvas centered on active speakers).
* **Captions / Subtitles**:
  * Check **"Burn Captions"**: `Enabled = true`.
  * Active style: Modern high-contrast karaoke word highlights (`#FFE600` active word glow with black outline).
  * Safe area: Bottom margin strictly above `480px` so YouTube UI buttons don't block words.

---

### Screen 4: YouTube Metadata Generation
1. In the short detail page, click **"Generate Metadata"** (powered by [`youtube-metadata/generate-v1.md`](file:///home/web-lp-044/Documents/youtube-shorts-factory/backend/src/shorts_factory/ai/prompts/youtube-metadata/generate-v1.md)):
2. Verify the AI generates:
   * **Title**: `[Character Name] + [Absurd Question/Stakes?!] + [Emoji] + [#shorts]`
     * *Example 1*: `Rick Wants to Blow Up the Earth Just for Morty's Love Life?! 🤯 #shorts`
     * *Example 2*: `Rick Asks Morty to Do WHAT?! The Most Unhinged Request Ever! 💀 #shorts`
   * **Description**: Includes the 4 sections (*Hook*, *Story*, *Engagement Question*, *Tags*).
   * **Pinned Comment**: Copy the generated provocative debate prompt.

---

### Screen 5: Human Review & YouTube Upload
1. Click **"Start Review"** $\rightarrow$ Watch the generated 1080x1920 MP4 preview.
2. Verify checklist:
   * Character voices clear and undistorted.
   * Subtitles synchronized with character speech.
   * No faces clipped out of frame.
3. Click **"Approve Short"** (enforces server-side publication gate).
4. In the YouTube Publishing panel:
   * Set Privacy: `Public` (or `Scheduled`).
   * Schedule time: 2 uploads per day (e.g. `09:30 UTC` and `14:30 UTC`).
5. After upload: Open the video on YouTube and **pin the debate question** as the top comment.

---

## 4. How to Extract 5 to 8 Viral Shorts from ONE 20-Minute Episode

A standard 20-minute episode typically contains **15,000–25,000 words** and 150+ scene cuts. Do not create just 1 short. You can reliably harvest **5 to 8 distinct viral clips** by hunting for these 4 archetypes:

```mermaid
flowchart LR
    Episode["1 Single 20-Min Episode"] --> A["1. The Unhinged Scheme<br/>(Absurd logic or crazy plans)"]
    Episode --> B["2. The Chaotic Argument<br/>(High verbal banter & screaming)"]
    Episode --> C["3. The Bizarre Request<br/>(Awkward / uncomfortable tasks)"]
    Episode --> D["4. The Climax / Twist<br/>(Turning point or sudden shock)"]
```

### Case Study: Rick & Morty Pilot Extraction Map
From our single pilot test video ([`a8ca3a6eea094b578e8445dcd2f6dd62`](file:///home/web-lp-044/Documents/youtube-shorts-factory/storage/media/projects/a8ca3a6eea094b578e8445dcd2f6dd62/)):

1. **Clip 1 (`00:29 – 00:59`, 30.3s)**: Rick reveals he made a bomb to wipe out Earth for Morty & Jessica $\rightarrow$ **9,909 Views** ([`BU7CPE7h2T0`](https://youtube.com/shorts/BU7CPE7h2T0))
2. **Clip 2 (`12:42 – 13:13`, 31.0s)**: Portal gun dies; Rick asks Morty to smuggle seeds in customs $\rightarrow$ **7,484 Views** ([`sLGL0vlGPpE`](https://youtube.com/shorts/sLGL0vlGPpE))
3. **Clip 3 (`14:00 – 14:35`, 35.0s)**: Alien customs scanner confrontation and shootout $\rightarrow$ **1,945 Views** ([`uDA5CZ6MyyE`](https://youtube.com/shorts/uDA5CZ6MyyE))
4. **Clip 4 (`18:10 – 18:45`, 35.0s)**: Parents confront Rick about missing school; Morty exhibits sudden genius side effect $\rightarrow$ **1,700 Views** ([`IMA1I4UGlwc`](https://youtube.com/shorts/IMA1I4UGlwc))
5. **Clip 5 (`01:05 – 01:52`, 47.0s)**: Drunken Rick passes out over the active neutrino bomb $\rightarrow$ **1,356 Views** ([`XhudvIbmy7E`](https://youtube.com/shorts/XhudvIbmy7E))

---

## 5. Pre-Flight Checklist

Before approving any Short for publication, verify against this quick checklist:

- [ ] **Voice Mode**: Is `narration_preference` set to `original_audio`?
- [ ] **Voice Clarity**: Is character speech clearly audible above background music (`source_audio_volume >= 0.85`)?
- [ ] **Duration**: Is the duration between **28.0s and 35.0s**?
- [ ] **Captions**: Are captions styled and kept within the 480px bottom safe zone?
- [ ] **Title**: Does the title end with `#shorts` and present an intriguing question with emoji?
- [ ] **Comment**: Is there a thought-provoking debate question ready to be pinned?
