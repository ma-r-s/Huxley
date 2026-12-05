#!/bin/sh
# Starts the Cloudflare Tunnel that puts huxley-front on the internet as
# https://try.ma-r-s.com (tunnel "huxley-try", remotely managed: its one
# route, try.ma-r-s.com -> http://localhost:8790, lives in Cloudflare).
# A tunnel of its own: grandpa's (tunnel.sh, walkie.ma-r-s.com) is never
# touched. Run on the Pi:  ~/huxley-front/scripts/pi/try-tunnel.sh
#
# - --network host: the connector reaches the front at localhost:8790.
# - Pinned version, Watchtower off, as for grandpa's.
# - The token is in ~/.config/huxley-try-tunnel/env (TUNNEL_TOKEN=..., mode 600), never here.
set -eu
version=2026.9.1
env="$HOME/.config/huxley-try-tunnel/env"
[ -f "$env" ] || { echo "no $env (TUNNEL_TOKEN=...)"; exit 2; }
docker rm -f huxley-try-tunnel >/dev/null 2>&1 || true
docker run -d --name huxley-try-tunnel --restart unless-stopped --network host \
  --label com.centurylinklabs.watchtower.enable=false \
  --env-file "$env" \
  "cloudflare/cloudflared:$version" tunnel --no-autoupdate run >/dev/null
echo "huxley-try-tunnel running (cloudflared $version): docker logs -f huxley-try-tunnel"
