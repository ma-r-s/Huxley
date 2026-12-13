#!/usr/bin/env bash
# Build the hotspot keeper APK without Gradle (aapt2, javac, d8, apksigner).
# Needs: brew install openjdk; brew install --cask android-commandlinetools;
#        sdkmanager "platforms;android-36" "build-tools;36.0.0"
# The signing key lives outside the repo (~/.android/hotspot-keeper.jks): keep
# it, an update signed with another key can't install over the old app.
set -euo pipefail
cd "$(dirname "$0")"

SDK=${ANDROID_SDK_ROOT:-/opt/homebrew/share/android-commandlinetools}
BT=$SDK/build-tools/36.0.0
JAR=$SDK/platforms/android-36/android.jar
export JAVA_HOME=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
export PATH="$JAVA_HOME/bin:$PATH"
KS=${KEEPER_KEYSTORE:-$HOME/.android/hotspot-keeper.jks}
VERSION_CODE=${VERSION_CODE:-1}
# Where the status reports go (Reporter.java): KEEPER_REPORT_URL and
# KEEPER_REPORT_TOKEN, kept outside the repo. Without the file the app
# reports nothing.
ENV_FILE=${KEEPER_ENV:-$HOME/.android/hotspot-keeper.env}
KEEPER_REPORT_URL=""
KEEPER_REPORT_TOKEN=""
# Assistant mode (T1.67): the Huxley voice socket it talks to, its bearer
# token (empty: none), and KEEPER_TALK_INJECT=1 for a test build that plays
# files/inject.wav instead of the mic. Overridable from the environment.
KEEPER_TALK_URL_ENV=${KEEPER_TALK_URL:-}
KEEPER_TALK_TOKEN_ENV=${KEEPER_TALK_TOKEN:-}
KEEPER_TALK_INJECT=${KEEPER_TALK_INJECT:-0}
KEEPER_TALK_URL=""
KEEPER_TALK_TOKEN=""
if [ -f "$ENV_FILE" ]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
fi
KEEPER_TALK_URL=${KEEPER_TALK_URL_ENV:-$KEEPER_TALK_URL}
KEEPER_TALK_TOKEN=${KEEPER_TALK_TOKEN_ENV:-$KEEPER_TALK_TOKEN}
# wss:// anywhere; plain ws:// only to this phone itself (adb reverse, tests).
[[ -z "$KEEPER_TALK_URL" || "$KEEPER_TALK_URL" =~ ^wss://[A-Za-z0-9.:/_?=\&-]+$ \
   || "$KEEPER_TALK_URL" =~ ^ws://(localhost|127\.0\.0\.1)(:[0-9]+)?(/[A-Za-z0-9./_?=\&-]*)?$ ]] \
   || { echo "bad KEEPER_TALK_URL (wss://, or ws:// to localhost only)" >&2; exit 1; }
[[ -z "$KEEPER_TALK_TOKEN" || "$KEEPER_TALK_TOKEN" =~ ^[A-Za-z0-9_-]{32,}$ ]] || { echo "bad KEEPER_TALK_TOKEN" >&2; exit 1; }
[[ "$KEEPER_TALK_INJECT" =~ ^[01]$ ]] || { echo "bad KEEPER_TALK_INJECT" >&2; exit 1; }
[[ -z "$KEEPER_REPORT_URL" || "$KEEPER_REPORT_URL" =~ ^https://[A-Za-z0-9./_-]+$ ]] || { echo "bad KEEPER_REPORT_URL" >&2; exit 1; }
[[ -z "$KEEPER_REPORT_TOKEN" || "$KEEPER_REPORT_TOKEN" =~ ^[A-Za-z0-9_-]{32,}$ ]] || { echo "bad KEEPER_REPORT_TOKEN" >&2; exit 1; }

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/gen" "$OUT/res-gen/values"
cat > "$OUT/res-gen/values/report.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="report_url" translatable="false">$KEEPER_REPORT_URL</string>
    <string name="report_token" translatable="false">$KEEPER_REPORT_TOKEN</string>
    <string name="talk_url" translatable="false">${KEEPER_TALK_URL//&/&amp;}</string>
    <string name="talk_token" translatable="false">$KEEPER_TALK_TOKEN</string>
    <string name="talk_inject" translatable="false">$KEEPER_TALK_INJECT</string>
</resources>
XML

# The phone's own phrases, in the persona's voice (PhoneVoice.java).
mkdir -p "$OUT/res-gen/raw"
cp ../../server/personas/abuelos/sounds/phone_*.wav "$OUT/res-gen/raw/"

"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" compile --dir "$OUT/res-gen" -o "$OUT/res-gen.zip"
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml -o "$OUT/unsigned.apk" "$OUT/res.zip" "$OUT/res-gen.zip" \
  --java "$OUT/gen" --min-sdk-version 33 --target-sdk-version 34 \
  --version-code "$VERSION_CODE" --version-name "1.$VERSION_CODE"
"$JAVA_HOME/bin/javac" --release 17 -Xlint:-options -classpath "$JAR" -d "$OUT/classes" \
  $(find src "$OUT/gen" -name '*.java')
"$BT/d8" --release --lib "$JAR" --min-api 33 --output "$OUT" $(find "$OUT/classes" -name '*.class')
(cd "$OUT" && zip -q -j unsigned.apk classes.dex)
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

if [ ! -f "$KS" ]; then
  mkdir -p "$(dirname "$KS")"
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$KS" -storepass android -keypass android \
    -alias keeper -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Hotspot Keeper" >/dev/null
fi
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android \
  --ks-key-alias keeper --out "$OUT/hotspot-keeper.apk" "$OUT/aligned.apk"
rm -rf "$OUT/res-gen" "$OUT/res-gen.zip" # the token in clear (the APK holds it too: build/ is never committed)
echo "$OUT/hotspot-keeper.apk reports=$([ -n "$KEEPER_REPORT_URL" ] && echo on || echo off)" \
  "talk=$([ -n "$KEEPER_TALK_URL" ] && echo on || echo off) inject=$KEEPER_TALK_INJECT"
