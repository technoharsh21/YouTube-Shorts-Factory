# Qwen3-ASR runtime

The backend uses Qwen3-ASR-1.7B with Qwen3-ForcedAligner-0.6B for transcription
and word timestamps. Qwen runs in a persistent isolated Python process because
its `transformers==4.57.6` requirement conflicts with Chatterbox's
`transformers==5.2.0` requirement in the backend environment.

Create the CPU runtime with:

```bash
uv venv "$HOME/.cache/youtube-shorts-factory-qwen" --python 3.12
uv pip install \
  --python "$HOME/.cache/youtube-shorts-factory-qwen/bin/python" \
  --index-url https://pypi.org/simple \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match \
  qwen-asr==0.0.6 torch==2.6.0+cpu
```

The worker downloads the model and aligner from Hugging Face on first use; both
are cached under the normal Hugging Face cache. Set `SSF_QWEN_ASR_PYTHON` if the
runtime lives somewhere other than the default path. CPU inference works but
can be substantially slower than GPU inference.
