#!/usr/bin/env bash
set -euo pipefail

# Run from the repository root, passing the directory containing the Caleb model.
model_dir="${1:?usage: scripts/setup-core-voice.sh /path/to/Caleb-model-directory}"
root="$(cd "$(dirname "$0")/.." && pwd)"
target="$root/storage/media/voices/caleb"
for filename in Caleb-Child-voce-dub-fan-animation.pth added_IVF47_Flat_nprobe_1_Caleb-Child-voce-dub-fan-animation_v2.index; do
  test -f "$model_dir/$filename" || { echo "Missing: $model_dir/$filename" >&2; exit 1; }
done
mkdir -p "$target"
cp "$model_dir/Caleb-Child-voce-dub-fan-animation.pth" "$target/"
cp "$model_dir/added_IVF47_Flat_nprobe_1_Caleb-Child-voce-dub-fan-animation_v2.index" "$target/"
uv venv --python 3.10 "$root/storage/rvc-venv"
uv pip install --python "$root/storage/rvc-venv/bin/python" 'torch==2.5.1' 'torchaudio==2.5.1' --index-url https://download.pytorch.org/whl/cpu
uv pip install --python "$root/storage/rvc-venv/bin/python" 'rvc-python==0.1.5' 'demucs==4.0.1' 'setuptools<81'
echo "Core Caleb voice installed in $target"
