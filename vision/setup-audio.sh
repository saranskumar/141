#!/bin/sh
set -eu

cd "$(dirname "$0")"
test "$(uname -m)" = aarch64
image=${1:-ghcr.io/arduino/app-bricks/python-apps-base:0.13.2}
model=vosk-model-small-en-us-0.15
mkdir -p runtime/models

# Extract Debian packages into this app so App Lab can recreate its container.
docker run --rm -i --user 0 -v "$PWD:/app" --entrypoint /bin/sh "$image" -s <<'CONTAINER'
set -eu
mkdir -p /tmp/audio-debs /app/runtime/espeak
printf '%s\n' 'deb https://deb.debian.org/debian trixie main' > /etc/apt/sources.list
cd /tmp/audio-debs
apt-get -o Dir::Etc::sourceparts=- update
apt-get -o Dir::Etc::sourceparts=- download espeak-ng espeak-ng-data libespeak-ng1 libpcaudio0 libsonic0
for package in ./*.deb; do dpkg-deb -x "$package" /app/runtime/espeak; done
owner=$(stat -c '%u:%g' /app)
chown -R "$owner" /app/runtime/espeak
CONTAINER

if [ ! -s "runtime/models/$model/am/final.mdl" ]; then
    archive=$(mktemp)
    trap 'rm -f "$archive"' EXIT
    curl -fsSL --retry 2 "https://alphacephei.com/vosk/models/$model.zip" -o "$archive"
    unzip -qo "$archive" -d runtime/models
fi
