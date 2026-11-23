# Core voice conversion

New Core compilations default to the Caleb voice. Select **Original source audio** in the Core presentation controls to opt out. The setting is saved with each compilation and used for new renders and rerenders; ordinary Shorts are unaffected.

The model and index are copied into `storage/media/voices/caleb/`, not referenced from Downloads. The separate CPU runtime lives in `storage/rvc-venv/`. Both are ignored runtime data. To install on another machine (requires `uv`, `ffmpeg`, and network access for model weights):

```bash
bash scripts/setup-core-voice.sh "/path/to/folder/containing/Caleb-Child-voce-dub-fan-animation.pth"
```

This converts **all speakers** in each selected Core moment: Demucs separates vocals from the music/effects bed, RVC converts the vocal stem, then FFmpeg mixes both stems to the moment's original duration. Separation is imperfect; a little original voice may remain in the effects bed. If a model/runtime is unavailable or conversion fails, rendering fails visibly rather than silently restoring the original soundtrack. CPU rendering is substantially slower than the original-audio option. The first run downloads the Demucs separation model and RVC base models; later runs use their local cache.

The video footage is unchanged. Voice conversion does not remove visual copyright matches or establish rights to use a third-party character, model, or source recording.
