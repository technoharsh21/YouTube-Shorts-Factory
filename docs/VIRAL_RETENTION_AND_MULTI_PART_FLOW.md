# Viral Retention & Multi-Part Series System: Design & Architecture Flow

This document details the refined architectural and UX design based on your feedback:
1. **Universal Modern Subtitles**: Retiring legacy plain subtitles and standardizing on dynamic karaoke word-by-word highlighting (`#FFE600` active word glow, solid 5px black outline) as the universal default across all generated Shorts.
2. **Interactive Visual Studio (Multi-Element Drag & Drop)**: Visual repositioning of the **Channel Logo**, **Hook Headline Banner**, and **Subtitles Block** on the 9:16 phone canvas.
3. **AI Contextual Hook & Title Generator**: An interactive AI suggester that reads the scene's **actual transcribed dialogue** to recommend 3 high-converting viral hooks and sequential titles.
4. **Two-Stage Workflow (Configure AFTER Transcribing)**:
   - In **Step 2 (Configure)**: We add a new video type **"🎬 Episodic Shorts Series"** alongside existing types (`Recap`, `Highlights`, `Pack`). The user only sets high-level series parameters (number of parts, length bounds). The old implementation (`recap`, `highlights`, `pack`) works **as-is without regression**.
   - **Post-Transcription Studio (Step 5)**: Only *after* Whisper transcribes the video and moment candidates are generated does the user see the real transcript dialogue, invoke the AI Hook Generator, drag & drop canvas elements, and review Part 1/Part 2/Part 3.
5. **Same-Project Multi-Part Guarantee**: All sequential parts (**Part 1, Part 2, Part 3**) are generated **strictly inside the same project** with matching visual branding, identical canvas coordinates, sequential `[PART 1]` badges, and cross-linked descriptions.

---

## 1. High-Level Architecture Flow

```mermaid
flowchart TD
    subgraph Step 1 & 2: Project Creation & Style Selection
        A["Step 1: Upload Long-Form Video (e.g. Rick & Morty S01E01)"] --> B["Step 2: Choose Video Type"]
        B -->|Existing Modes (Unchanged)| C1["📖 Full Episode Story Recap"]
        B -->|Existing Modes (Unchanged)| C2["🚀 Viral Hook / Drama / Anime Moments"]
        B -->|Existing Modes (Unchanged)| C3["📦 1-Click Omni-Production Pack"]
        B -->|NEW Option| D["🎬 Episodic Shorts Series<br/>(Choose 2-5 Parts, Length Bounds)"]
    end

    subgraph Step 3 & 4: Automatic Transcription & AI Moments
        D --> E["Step 3: Whisper Audio Transcription & Scene Detection"]
        C1 --> E
        C2 --> E
        C3 --> E
        E --> F["Step 4: AI Retention Scoring & Candidate Extraction"]
    end

    subgraph Step 5: Post-Transcription Series Studio
        F --> G["Step 5: Studio with Real Verbatim Transcripts"]
        
        G --> H["✨ AI Contextual Hook & Title Suggester<br/>(Reads dialogue -> Generates 3 Viral Hooks & Sequential Titles)"]
        G --> I["Multi-Element Drag & Drop Canvas:<br/>- 🟦 Logo Watermark [X, Y, Size, Opacity]<br/>- 🟨 Hook Headline Banner [Y-position, Duration]<br/>- 🟩 Subtitles Block [Y-position above/below faces]"]
        G --> J["Same-Project Multi-Part Series Engine:<br/>- Part 1: [PART 1] badge + Custom Hook<br/>- Part 2: [PART 2] badge + Custom Hook<br/>- Part 3: [PART 3] badge + Custom Hook<br/>All stored in the SAME project"]
    end

    subgraph Step 6 & 7: Production & YouTube Scheduling
        J --> K["Universal Modern Karaoke Subtitles<br/>(#FFE600 Yellow Active Word Glow, 5px Black Stroke)"]
        K --> L["FFmpeg Multi-Beat Rendering (1080x1920)"]
        L --> M["YouTube Auto-Scheduler:<br/>- Paced slots (09:30, 14:30, 19:30)<br/>- Cross-promotional binge links in descriptions"]
    end
```

---

## 2. Step 2 Wizard Update: "Episodic Shorts Series"

### What Changes in Step 2:
In Step 2 of the wizard (`apps/web/src/components/wizard.tsx`), we add a dedicated option to `WIZARD_STYLES`:

```typescript
{
  id: 'series',
  mode: 'series',
  renderProfile: 'shorts_series',
  defaultTone: 'viral_hook',
  title: '🎬 Episodic Shorts Series',
  badge: 'Multi-Part Sequential Flow',
  description: 'Splits episode into sequential Parts (Part 1, Part 2, Part 3) with identical visual branding, sequential badges, and AI-generated hooks from real transcripts.',
  tags: ['Multi-Part Series', 'Sequential Badges', 'AI Dialogue Hooks', 'Same-Project Guarantee'],
}
```

### What is Configured in Step 2:
* **Number of Sequential Parts**: Choose 2, 3, 4, or 5 parts (default: 3 parts).
* **Target Part Duration**: 30s to 60s per part.
* **Intro / Outro Skip**: Skip opening intro (e.g. 90s) and ending credits.
* **Audio / Voice Framing**: Default background music track & volume.

> [!IMPORTANT]
> **No Blind Hook Guessing**: We do **NOT** ask the user to type hooks or drag & drop canvas elements in Step 2 because the video is not yet transcribed. That configuration is deferred to Step 5 where the real dialogue is visible.

### Backward Compatibility Guarantee:
* Existing options (`recap`, `viral_hook`, `story_drama`, `anime_recap`, `pack`, `custom`) remain **100% untouched and functional**.
* If the user selects `recap` or `pack`, the system follows the existing battle-tested path.

---

## 3. Step 5: Post-Transcription "Series Studio & Visual Customizer"

Once Step 3 (Whisper Transcription) and Step 4 (Moments Detection) finish, Step 5 opens with real transcript data.

### 3.1. Dialogue-Aware AI Hook & Title Suggester
Because Whisper transcription is complete, the AI knows the exact dialogue spoken in each part.

* Creator clicks **"✨ Suggest with AI"** on any part.
* Backend calls `POST /candidates/{id}/suggest-hooks` passing the candidate transcript dialogue and character context.
* AI returns **3 psychological viral hook angles**:
  1. **Curiosity Gap**: *"Nobody Expected Rick To Ask For THIS... 💀"*
  2. **High Stakes / Drama**: *"The Most Illegal Request In The Universe 😱"*
  3. **Comedic Punchline**: *"Morty's Worst Day At Interdimensional Customs 🚀"*
* **1-Click Apply**: Clicking any option automatically populates:
  - The Top Hook Headline Banner text.
  - The YouTube SEO upload title (`[PART 1] Rick's Craziest Request Ever! 💀 | Rick and Morty #shorts`).
  - The cross-promotional description link.

---

### 3.2. Multi-Element Interactive Canvas (WYSIWYG 9:16 Mockup)

Creators can click and drag three distinct visual layers on the phone preview:

| Visual Element | Draggable / Configurable Properties | Visual Role |
| :--- | :--- | :--- |
| **1. Channel Logo** | `x`, `y`, `width`, `opacity` | Brand identification (Top Left / Right) |
| **2. Hook Headline Banner** | `hook_y`, text, full vs intro duration (5s) | Top curiosity grabber ("WAIT FOR THE END 💀") |
| **3. Subtitles Block** | `caption_y`, font scale | Dynamic karaoke captions positioned above/below faces |

#### Canvas Studio Features:
* **Direct Manipulation**: Click any layer on the 9:16 phone canvas to drag it vertically or horizontally.
* **Magnetic Snap Guides**: Soft snaps for Horizontal Center ($X = 540\text{px}$), Top Safe Margin ($Y \ge 144\text{px}$), and Bottom YouTube UI Margin ($Y \le 1680\text{px}$).
* **Synchronized Inheritance**: When configured for Part 1, the coordinates automatically propagate to Part 2 and Part 3 so the entire series looks visually identical.

---

### 3.3. Same-Project Multi-Part Guarantee

To prevent chaotic multi-project fragmentation:
* All parts (**Part 1, Part 2, Part 3**) are created as Shorts under the **same project ID**.
* They share:
  - The same source video file and Whisper transcript artifacts.
  - The same channel logo coordinates and opacity.
  - The same hook banner Y-position and subtitle Y-position.
* **Sequential Badges**:
  - Part 1 gets pinned badge: `[PART 1]`
  - Part 2 gets pinned badge: `[PART 2]`
  - Part 3 gets pinned badge: `[PART 3]`
* **Cross-Promotional Metadata Linking**:
  - Part 1 description: *"Part 1 of Rick's wildest adventure! Check our channel for Part 2! ➡️ [Link]"*
  - Part 2 description: *"Part 2! Did you miss Part 1? Check our channel for Part 3! ➡️ [Link]"*

---

## 4. Universal Modern Karaoke Subtitles

### Retiring Legacy Subtitles
Plain white centered subtitles are permanently retired. All Shorts rendered by the engine now use dynamic karaoke word-by-word highlighting:

* **Active Word Glow**: Highlighted in `#FFE600` (Electric Yellow) with subtle luminance bloom.
* **Context Words**: Pure `#FFFFFF` (White) with 5px solid black outline (`#000000`).
* **Burst Pacing**: 2 to 3 words per burst (0.35s to 1.8s duration) centered at the user's customized `caption_y`.
* **Zero Missing Font Surprises**: Uses bundled `DejaVu Sans` (English) or `Noto Sans Devanagari` (Hindi).

---

## 5. Implementation Plan & Phases

| Phase | Scope | Deliverables |
| :--- | :--- | :--- |
| **Phase 1: Universal Subtitles** | Backend Subtitles | Enforce modern karaoke `#FFE600` active word glow as universal default in `subtitles/ass.py` and `subtitles/service.py`. Retire legacy plain subtitle rendering. |
| **Phase 2: Multi-Element Canvas Drag & Drop** | Web UI & ASS Generator | Upgrade `watermark-positioner.tsx` into a multi-element canvas studio allowing drag-and-drop of Logo, Hook Banner (`hook_y`), and Subtitles (`caption_y`). Bind to `GenerationConfig`. |
| **Phase 3: AI Dialogue Hook Suggester** | Backend API & AI Engine | Implement `POST /candidates/{id}/suggest-hooks` endpoint that reads candidate dialogue transcript and returns 3 viral hook angles. Add **"✨ Suggest with AI"** button in UI. |
| **Phase 4: Shorts Series Flow** | Wizard & Project Studio | Add `Shorts Series` card in Step 2 of `wizard.tsx`. Build the post-transcription Series Studio in Step 5 for multi-part generation inside the same project. |

---

## 6. Verification & Quality Gates

1. **Automated Testing**:
   - Backend unit tests for `hook_y`, `caption_y`, `suggest_hooks`, and ASS karaoke generation (`pytest backend/tests`).
   - Frontend TypeScript check (`pnpm --filter @ssf/web typecheck`).
2. **Backward Compatibility Check**:
   - Verify existing `recap`, `viral_hook`, and `pack` modes generate identically without errors.
3. **Multi-Part Verification**:
   - Verify generating a 3-part series creates 3 sequential shorts in the same project with matching coordinates, sequential `[PART 1]` / `[PART 2]` badges, and linked metadata.
