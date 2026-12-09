#!/bin/sh
set -eu

cd "$(dirname "$0")"
app=$(pwd)
host=$(hostname -s | tr '[:upper:]' '[:lower:]').local
ip=$(ip -o -4 addr show dev wlan0 scope global | awk 'NR == 1 {split($4, a, "/"); print a[1]}')
test -n "$ip" || { echo 'Connect UNO Q to the local Wi-Fi network first.' >&2; exit 1; }
systemctl is-active --quiet avahi-daemon

umask 077
ca="$HOME/.local/share/141-phone"
tls="$app/runtime/https"
mkdir -p "$ca" "$tls"
if [ ! -s "$ca/ca.key" ] || [ ! -s "$ca/ca.crt" ]; then
    if [ -e "$ca/ca.key" ] || [ -e "$ca/ca.crt" ]; then
        echo 'The existing 141 CA is incomplete. Restore its key and certificate before continuing.' >&2
        exit 1
    fi
    openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
        -keyout "$ca/ca.key" -out "$ca/ca.crt" -subj '/CN=141 Local Network Root CA' \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
        -addext 'keyUsage=critical,keyCertSign,cRLSign'
fi

endpoints="$host $ip"
if [ ! -s "$tls/server.crt" ] || [ ! -s "$tls/server.key" ] \
    || [ "$(cat "$tls/endpoints" 2>/dev/null || true)" != "$endpoints" ] \
    || ! openssl x509 -checkend 86400 -noout -in "$tls/server.crt" >/dev/null; then
    openssl req -new -newkey rsa:2048 -nodes -keyout "$tls/server.key" -out "$tls/server.csr" -subj "/CN=$host"
    cat > "$tls/leaf.ext" <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:$host,IP:$ip,DNS:localhost,IP:127.0.0.1
EOF
    openssl x509 -req -in "$tls/server.csr" -CA "$ca/ca.crt" -CAkey "$ca/ca.key" -CAcreateserial \
        -out "$tls/server.crt" -days 365 -sha256 -extfile "$tls/leaf.ext"
    printf '%s\n' "$endpoints" > "$tls/endpoints"
fi
cp "$ca/ca.crt" "$tls/141-local-ca.crt"

cat > "$tls/Caddyfile" <<'EOF'
{
    admin off
    persist_config off
    auto_https off
    servers {
        protocols h1 h2
    }
}
https://:8443 {
    tls /config/server.crt /config/server.key
    header Permissions-Policy "camera=(self), microphone=(self)"
    reverse_proxy 127.0.0.1:7000
}
EOF

image=${1:-caddy:2.10-alpine}
docker image inspect "$image" >/dev/null 2>&1 || docker pull "$image"
if docker container inspect 141-phone-https >/dev/null 2>&1; then
    test "$(docker inspect -f '{{index .Config.Labels "app"}}' 141-phone-https)" = 141-phone
    docker rm -f 141-phone-https >/dev/null
fi
docker run -d --name 141-phone-https --label app=141-phone --restart unless-stopped --network host \
    -v "$tls:/config:ro" "$image" caddy run --config /config/Caddyfile --adapter caddyfile >/dev/null

units="$HOME/.config/systemd/user"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
mkdir -p "$units"
cat > "$units/141-phone-mdns.service" <<EOF
[Unit]
Description=Advertise 141 Vision over mDNS

[Service]
ExecStart=/usr/bin/python3 $app/network/advertise.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
if systemctl --user daemon-reload; then
    systemctl --user enable 141-phone-mdns.service
    systemctl --user restart 141-phone-mdns.service
else
    echo 'The Avahi hostname remains available. The additional 141 Vision service could not be enabled.' >&2
fi

printf 'Wi-Fi URL https://%s:8443/\nDirect IP https://%s:8443/\nCA %s/141-local-ca.crt\n' "$host" "$ip" "$tls"
openssl x509 -in "$tls/141-local-ca.crt" -noout -sha256 -fingerprint
