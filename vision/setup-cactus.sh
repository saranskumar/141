#!/bin/sh
set -eu

# Run on UNO Q with the provisioned App Lab application running.
container=${1:-141-vision-main-1}
docker exec -e CACTUS_TELEMETRY=0 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -e XDG_CACHE_HOME=/app/runtime/cactus-cache "$container" sh -ec '
    runtime=/app/runtime/cactus
    cactus=/app/.cache/.venv/bin/cactus
    mkdir -p "$runtime"
    "$cactus" fetch
    library=$(find "$XDG_CACHE_HOME" -name libcactus.so -type f -print -quit)
    test -n "$library"
    staged=$(mktemp "$runtime/libcactus.so.XXXXXX")
    cp "$library" "$staged"
    mv -f "$staged" "$runtime/libcactus.so"
    for model in needle3 whistle mirage; do
        "$cactus" download "$model" --out "$runtime"
        test -s "$runtime/$model.cact"
    done
'
