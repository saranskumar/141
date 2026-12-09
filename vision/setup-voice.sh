#!/bin/sh
set -eu

cd "$(dirname "$0")"
voice=en_GB-jenny_dioco-medium
path=en/en_GB/jenny_dioco/medium
target="$PWD/runtime/piper"
mkdir -p "$target"
for file in "$voice.onnx" "$voice.onnx.json"; do
    if [ ! -s "$target/$file" ]; then
        curl -fsSL --retry 2 "https://huggingface.co/rhasspy/piper-voices/resolve/main/$path/$file" -o "$target/$file.part"
        mv "$target/$file.part" "$target/$file"
    fi
done

container=${1:-141-vision-main-1}
docker exec "$container" sh -ec '
    export UV_CACHE_DIR=/app/runtime/piper/uv-cache
    uv venv --allow-existing /app/runtime/piper/venv
    uv pip install --python /app/runtime/piper/venv/bin/python piper-tts==1.9.0
'
