# Rohan Updated voice

`Rohan Updated` is the default narration voice for the project's English and Hindi generation. The Generate Short voice selector and voice-preview action also let you choose another installed Piper voice.

The voice uses Chatterbox multilingual TTS on CPU. The Chatterbox model is downloaded from Hugging Face and cached on first use. The worker loads the model on its first synthesis and caches the speaker conditioning in memory for later jobs; each new narration still needs to be synthesized.

The local speaker reference is `runtime/voice-clones/rohan-updated.wav` and is ignored by Git. On another installation, put a clean, authorized reference clip at that path and run:

```bash
source .venv/bin/activate
UV_TORCH_BACKEND=cpu uv sync --project backend --active --extra dev
```

CPU synthesis is slower than Piper and can add several minutes to a video job, depending on narration length. No NVIDIA GPU is required.
