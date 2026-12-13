#!/usr/bin/env bash
# Updates his phone's app and reads its log with no cable, through the
# server on the Pi (README "Updates and logs with no cable").
#   ./ota.sh offer      offer build/hotspot-keeper.apk: the phone installs it
#   ./ota.sh withdraw   offer nothing
#   ./ota.sh log        ask for its log and print it when it comes (up to 35 min)
#   ./ota.sh status     what is offered and what it sent last
# PI / PI_DIR point somewhere else for a test.
set -euo pipefail
cd "$(dirname "$0")"

PI=${PI:-mario@100.75.152.70}
DIR=${PI_DIR:-huxley/server/runtime/companion}
SDK=${ANDROID_SDK_ROOT:-/opt/homebrew/share/android-commandlinetools}
BT=$SDK/build-tools/36.0.0
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
APK=$TMP/app.apk # a copy: another build must not swap it between the checks and the upload
KS=${KEEPER_KEYSTORE:-$HOME/.android/hotspot-keeper.jks}
export JAVA_HOME=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
export PATH="$JAVA_HOME/bin:$PATH"

pi() { ssh -o ConnectTimeout=10 "$PI" "$@"; }
value() { "$BT/aapt2" dump resources "$APK" | grep -A1 "string/$1\$" | sed -n 's/.*"\(.*\)".*/\1/p' | tail -1; }

case "${1:-status}" in
  offer)
    cp build/hotspot-keeper.apk "$APK"
    # The same refusals as handback.sh: a test build would leave him without Huxley.
    case "$(value talk_url)" in wss://*) ;; *) echo "refused: a test build (no wss:// server)" >&2; exit 3 ;; esac
    case "$(value talk_inject)" in 0 | false) ;; *) echo "refused: a test build (injected speech)" >&2; exit 3 ;; esac
    [ -n "$(value report_url)" ] || { echo "refused: a build that reports nothing" >&2; exit 3; }
    code=$("$BT/aapt2" dump badging "$APK" | sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p")
    key=$("$BT/apksigner" verify --print-certs "$APK" 2>/dev/null | sed -n 's/.*SHA-256 digest: //p' | head -1)
    mine=$(keytool -exportcert -keystore "$KS" -storepass android -alias keeper 2>/dev/null | shasum -a 256 | cut -d' ' -f1)
    [ -n "$key" ] && [ "$key" = "$mine" ] || { echo "refused: not signed with $KS" >&2; exit 3; }
    # The app's own address and token must get an answer, or it would never
    # hear of another update. Read from stdin: not in the process list.
    host=$(value talk_url | sed -E 's#^wss://([^/?]+).*#\1#')
    http=$(printf 'header = "Authorization: Bearer %s"\n' "$(value talk_token)" \
      | curl -s -m 20 -o /dev/null -w '%{http_code}' -K - "https://$host/companion/manifest.json" || true)
    [ "$http" = 200 ] || { echo "refused: https://$host/companion answers $http to this build's token (401: wrong token; 426: the server there is older)" >&2; exit 3; }
    had=$(pi "cat $DIR/offer.json 2>/dev/null" | tr -dc 0-9 || true)
    [ "$code" -gt "${had:-0}" ] || { echo "refused: $code isn't newer than the offered $had (VERSION_CODE=$((had + 1)) ./build.sh)" >&2; exit 3; }
    pi "umask 077 && mkdir -p $DIR && chmod 700 $DIR && cat > $DIR/$code.part" < "$APK"
    want=$(shasum -a 256 "$APK" | cut -d' ' -f1)
    got=$(pi "sha256sum $DIR/$code.part 2>/dev/null || shasum -a 256 $DIR/$code.part" | cut -d' ' -f1)
    [ "$want" = "$got" ] || { echo "the copy on the Pi is damaged: not offered" >&2; exit 1; }
    pi "cd $DIR && mv $code.part $code.apk && printf '{\"version_code\": %d}\n' $code > offer.tmp && mv offer.tmp offer.json"
    echo "offered $code: the phone installs it at its next check (about every 15 min, when it is idle)"
    ;;
  withdraw)
    pi "rm -f $DIR/offer.json"
    echo "nothing offered"
    ;;
  log)
    id=ask-$(date +%s)
    pi "umask 077 && mkdir -p $DIR && echo $id > $DIR/want-log"
    echo "asked; waiting for the phone (up to 35 min)" >&2
    for _ in $(seq 1 140); do
      # Only a clear "not wanted any more" is an answer, never a failed ssh.
      if [ "$(pi "cat $DIR/want-log 2>/dev/null || echo arrived" || echo unreachable)" = arrived ]; then
        pi "cat $DIR/logs/$id.*" | gunzip
        exit 0
      fi
      sleep 15
    done
    echo "no answer: off, no signal, or an app older than 24. It is still asked for." >&2
    exit 1
    ;;
  status)
    pi "cd $DIR 2>/dev/null || { echo 'nothing offered yet'; exit 0; }; echo offer: \$(cat offer.json 2>/dev/null || echo none); echo asked log: \$(cat want-log 2>/dev/null || echo none); echo last logs:; ls -lt logs 2>/dev/null | sed -n 2,5p"
    ;;
  *)
    echo "usage: $0 offer|withdraw|log|status" >&2
    exit 2
    ;;
esac
