"""JSON-lines subprocess bridge, executed with the isolated qwen-asr Python."""

from __future__ import annotations

import contextlib
import json
import sys
from typing import Any


def main() -> None:
    model_name, aligner_name = sys.argv[1:3]
    requested_device = sys.argv[3].strip().lower() if len(sys.argv) > 3 else "auto"
    model: Any = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                if model is None:
                    import torch
                    from qwen_asr import Qwen3ASRModel  # type: ignore[import-not-found]

                    use_cuda = (
                        requested_device == "cuda"
                        or (requested_device == "auto" and torch.cuda.is_available())
                    )
                    device_map = "cuda:0" if use_cuda else "cpu"
                    if use_cuda:
                        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
                    else:
                        dtype = torch.bfloat16

                    model = Qwen3ASRModel.from_pretrained(
                        model_name,
                        dtype=dtype,
                        device_map=device_map,
                        forced_aligner=aligner_name,
                        forced_aligner_kwargs={
                            "dtype": dtype,
                            "device_map": device_map,
                        },
                        max_inference_batch_size=1,
                        max_new_tokens=1024,
                    )
                result = model.transcribe(
                    audio=request["audio"],
                    language=request.get("language"),
                    return_time_stamps=True,
                )[0]
                import soundfile  # type: ignore[import-untyped]

                duration = soundfile.info(request["audio"]).duration
            response = {
                "language": str(result.language or ""),
                "duration_s": float(duration),
                "words": [
                    {
                        "text": str(word.text),
                        "start": float(word.start_time),
                        "end": float(word.end_time),
                    }
                    for word in (result.time_stamps or [])
                ],
            }
        except Exception as exc:  # noqa: BLE001
            response = {"error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
