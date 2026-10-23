# YouTube Shorts Factory — Complete Product Specification

## Current release workflow (2026-10-23)

The project wizard presents three creation styles: Story recap, Highlight
moments, and Multi-part series. The old Dramatic Cinema, Anime Explainer,
Custom/Classic Highlights and Omni-Production Pack choices are retired.
Historical descriptions below do not reactivate these features.

Autopilot renders shorts for manual review. The review tab shows undecided
renders; Reviewed filters Approved, Rejected, and Published. Every rendered
short can be downloaded. Approved shorts are uploaded by the creator outside
the app; Mark Published records status and an optional HTTPS YouTube URL only.
No OAuth connection, automatic upload, automatic scheduling, or Offline AI
computer/package workflow is provided. Older sections below describe historical
designs and do not override this workflow.

## Current creator configuration (confirmed 2026-10-21)

Focus on English-dubbed cartoons/anime and all existing short types. Main shorts
start with a 30–60s discovery range and 50s recap target; shorter teasers are
allowed. Hindi variants remain optional. Keep the configured Gemini model.
Narration should match the scene's emotion, rather than forcing comedy or loops.
Series must retain shared part ordering/context and avoid promising a nonexistent
next part. Packs return shortages rather than duplicate filler scenes.

## 1. Product Goal

Build a local-first application that converts legally usable long-form videos into original, commentary-driven YouTube Shorts.

Input is content-agnostic:
- movies
- cartoons
- TV episodes
- podcasts
- interviews
- documentaries
- educational videos
- gaming videos
- lectures
- user-owned long-form videos
- licensed/public-domain material

Core pipeline:

Long Video
→ Media Analysis
→ Transcript / Scenes / Audio / Vision
→ Candidate Moments
→ AI Selection
→ Original Narration
→ Piper TTS
→ Vertical Rendering
→ Review
→ Metadata
→ YouTube Upload/Schedule

## 2. Two Processing Modes

### Mode A — Full Local Factory

Long Video
→ FFmpeg
→ faster-whisper
→ PySceneDetect
→ Media Intelligence
→ Candidate Engine
→ AI Provider
→ Narration
→ Piper
→ FFmpeg Renderer
→ Review
→ YouTube

### Mode B — OpenShorts Assisted

Long Video
→ OpenShorts self-hosted or legitimately obtained clean output
→ Our App
→ Post Processing
→ Review
→ Metadata
→ YouTube

OpenShorts is optional.

Never implement:
- hosted watermark removal
- attribution removal
- DRM bypass
- subscription bypass
- hosted plan restriction bypass

## 3. Project Management

Support:
- create/rename/delete projects
- project history
- resume interrupted projects
- processing status
- project settings
- asset browser
- search/filter
- project duplication where useful

Every project has persistent state.

## 4. Source Video

Support:
- upload/import
- drag/drop
- preview
- duration
- resolution
- FPS
- codec
- audio information
- FFmpeg validation
- SHA-256 source hash
- duplicate source detection

The source hash must be stored in provenance.

## 5. User Short Requirements

User configures:
- number of Shorts
- min/max duration
- funny
- unexpected
- emotional
- action
- reaction
- interesting
- best dialogue
- educational
- dramatic
- custom
- character/subject
- natural-language instruction
- language
- narration on/off
- TTS voice
- TTS speed

Custom instructions must reach the AI selection layer.

## 6. Media Intelligence Layer

Create a modular layer combining:

### Transcript intelligence
- faster-whisper
- word timestamps
- segment timestamps

### Scene intelligence
- PySceneDetect
- shot/scene boundaries

### Visual intelligence
Architecture must allow:
- Qwen-VL
- Gemini Vision
- CLIP
- SigLIP
- MediaPipe
- YOLO
- face tracking
- subject tracking

### Audio intelligence
Architecture should allow:
- laughter
- applause
- shouting
- crying
- explosion
- crowd reaction
- music
- silence

The first implementation may keep advanced audio/vision optional.

Do not send every video frame to an LLM.

Use scene detection and representative-frame sampling.

## 7. Candidate Engine

Generate many candidate moments before expensive AI reasoning.

Candidate fields should include:
- candidate ID
- source video ID
- start/end
- duration
- scene IDs
- transcript segments
- representative frames
- visual/audio features when available
- candidate status

Candidates must be deterministic/reproducible where possible.

## 8. AI Provider Abstraction

Never hard-code one provider.

Interface:

```typescript
interface AIProvider {
  analyzeCandidates(input: CandidateAnalysisInput): Promise<CandidateAnalysisResult>;
  generateNarration(input: NarrationInput): Promise<NarrationResult>;
  generateMetadata(input: MetadataInput): Promise<MetadataResult>;
}
```

Providers:
- Webelight/Qwen
- Gemini
- Ollama
- OpenAI-compatible APIs

Provider configuration must come from environment/config.

## 9. AI Selection

AI receives:
- user requirements
- transcript
- timestamps
- scenes
- candidate metadata
- representative frames

AI returns:
- selected
- score
- category
- start/end
- reason
- hook potential
- visual interest
- context completeness
- narration fit

Do not treat LLM score as objective truth.

Code must perform deterministic overlap/deduplication.

## 10. Quality Scoring Model

Do not use only one generic AI score.

Maintain separate quality signals such as:

- hook strength
- visual interest
- audio clarity
- context completeness
- novelty
- narration fit
- duration fit
- duplicate penalty

Example internal model:

```text
quality_score =
  weighted combination of quality signals
  - duplicate/overlap penalties
```

Weights must be configurable.

Keep:
- raw AI scores
- deterministic scores
- final ranking score

Separate AI confidence from application quality score.

## 11. Narration

Generate:
- hook
- commentary
- ending
- full narration
- estimated duration
- narration timing

Rules:
- original commentary
- do not simply repeat source dialogue
- do not pretend to be characters
- do not invent unsupported events
- do not invent character names
- remain grounded in evidence available to the AI

Narration must be synchronized conceptually with visual events.

Avoid describing an event before it happens.

## 12. TTS

Use Piper locally.

Preferred current voice:
`en_US-ryan-high`

Configurable:
- voice
- language
- speed
- volume
- pauses

Generate WAV and preserve its provenance.

## 13. Vertical Rendering

Default:
- 1080x1920
- 30 FPS
- H.264
- AAC
- yuv420p
- faststart
- blurred 9:16 background
- centered sharp 16:9 source
- original audio low
- AI narration primary
- no burned subtitles by default

Smart reframing should be pluggable:
- face tracking
- subject tracking
- speaker tracking
- dynamic crop
- shot-aware crop

## 14. Review Dashboard

For each Short show:
- preview
- source range
- score breakdown
- category
- reason
- script
- narration
- duration
- provider/model
- prompt version
- processing history

Actions:
- approve
- reject
- edit script
- regenerate script
- regenerate narration
- change source range
- re-render
- create version

Publishing must require explicit approval.

## 15. Why This Short?

Review UI must explain selection using evidence-backed reasons, for example:

- strong visual reaction
- clear setup/payoff
- matches user instruction
- good duration
- no overlap with selected Shorts
- narration can explain the moment independently

This explanation must be derived from stored AI/application signals, not invented by the UI.

## 16. Versioning

Do not overwrite important generated assets.

Example:

```text
short_001/
  versions/
    v001/
    v002/
    v003/
  current/
```

Track:
- script version
- narration version
- render version
- source range
- metadata
- configuration

## 17. Provenance / Reproducibility

Every generated Short must record where it came from.

Store:
- source video ID
- source SHA-256
- source start/end
- scene IDs
- transcript segment IDs
- candidate ID
- AI job ID
- AI provider
- AI model
- prompt version
- script version
- TTS provider/model/voice
- renderer version
- FFmpeg version
- relevant configuration
- creation timestamp

If possible, store:
- model parameters
- random seed
- software versions

A Short should be reproducible or explain why exact reproduction is impossible.

## 18. Prompt Registry

Prompts must not be scattered through source code.

Store versioned prompts:

```text
prompts/
  moment-selection/
    v001.md
    v002.md
  narration/
    v001.md
  metadata/
    v001.md
```

Every AI result records:
- prompt name
- prompt version
- provider
- model

Prompt changes must be traceable.

## 19. AI Response Validation

Never trust raw LLM JSON.

Pipeline:

LLM
→ JSON extraction
→ schema validation
→ business validation
→ normalization
→ persistence

Use Zod for TypeScript and/or Pydantic for Python.

Validate:
- timestamps
- ranges
- score bounds
- enum values
- required fields
- duration limits
- candidate IDs
- no unsupported references

Invalid responses:
- retry when appropriate
- otherwise mark the job failed with a useful error

## 20. Job Queue

Every expensive operation should be represented as a persistent job.

States:

```text
PENDING
RUNNING
COMPLETED
FAILED
CANCELLED
RETRYING
```

Support:
- retry
- cancellation
- progress
- logs
- worker ownership
- stale-job recovery
- concurrency control
- idempotency

Examples:
- analysis
- candidate generation
- AI selection
- script generation
- TTS
- rendering
- AI export/import
- YouTube upload

Never allow two workers to process the same job simultaneously.

## 21. Crash Recovery

If the app stops:
- resume from persistent state
- do not regenerate completed artifacts
- identify stale RUNNING jobs
- safely retry/recover

Example:
If TTS is complete for 8/20 Shorts, continue at 9.

## 22. Offline AI Computer

GPU PC:
- source video
- FFmpeg
- Whisper
- scene detection
- candidate generation
- TTS
- rendering

AI PC:
- Qwen
- Gemini
- Ollama
- other AI provider

Transfer through:
- USB
- HDD
- SSD

Original video stays on GPU PC.

AI package:

```text
ai_job_0001/
  request.json
  transcript.json
  scenes.json
  candidates.json
  frames/
  manifest.json
```

Result:

```text
ai_result_0001/
  selected_moments.json
  scripts.json
  narration_timing.json
  metadata.json
  manifest.json
```

Use manifest/version/checksum validation.

## 23. Storage Management

Video processing can consume large storage.

Support policies for:
- temporary files
- extracted frames
- rejected Shorts
- old versions
- AI job packages
- rendered outputs

Allow:
- keep
- archive
- delete

Never delete source media automatically without explicit policy/confirmation.

## 24. YouTube Metadata

Generate:
- title
- description
- hashtags
- tags
- category suggestions

Metadata must be grounded in actual Short content.

## 25. YouTube Publishing

Support:
- Google OAuth
- private
- unlisted
- public
- scheduling
- status
- retry
- video ID

Require explicit user approval before publishing.

## 26. Batch Processing

Example:

Long Video
→ hundreds of candidates
→ AI ranking
→ top candidates
→ scripts
→ TTS
→ rendering
→ review
→ upload/schedule

All stages must be resumable.

## 27. GPU

Support:
- NVIDIA CUDA
- NVENC
- CPU fallback
- hardware detection

Do not assume NVIDIA exists.

## 28. Resource Controls

Configurable:
- CPU workers
- GPU usage
- Whisper model
- batch size
- concurrent renders
- temp storage
- output directory

## 29. API / CLI / MCP

Eventually support:
```text
shorts create
shorts analyze
shorts candidates
shorts ai-export
shorts ai-import
shorts generate
shorts render
shorts review
shorts upload
```

MCP is a later phase.

## 30. Security

Never expose:
- API keys
- OAuth secrets
- tokens

Use `.env` and `.env.example`.

## 31. Analytics / Learning

Later support:
- Short performance
- retention if available
- views
- likes
- comments
- upload time
- source category
- AI selection features

Do not automatically claim that a feature caused performance changes without evidence.
