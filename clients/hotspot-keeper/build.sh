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

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/gen"

"$BT/aapt2" compile --dir res -o "$OUT/res.zip"
"$BT/aapt2" link -I "$JAR" --manifest AndroidManifest.xml -o "$OUT/unsigned.apk" "$OUT/res.zip" \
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
echo "$OUT/hotspot-keeper.apk"
