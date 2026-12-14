#!/usr/bin/env bash
# The app's Android-free parts (contact matching, the WebSocket client),
# tested on this Mac with the same JDK build.sh uses. No device needed.
set -euo pipefail
cd "$(dirname "$0")/.."
export JAVA_HOME=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
"$JAVA_HOME/bin/javac" --release 17 -Xlint:-options -d "$OUT" \
  src/org/huxley/keeper/ContactMatch.java src/org/huxley/keeper/Volume.java src/org/huxley/keeper/BatteryVoice.java src/org/huxley/keeper/Companion.java src/org/huxley/keeper/Quiet.java src/org/huxley/keeper/Wav.java src/org/huxley/keeper/WhatsappKeep.java src/org/huxley/keeper/WsClient.java tests/*.java
"$JAVA_HOME/bin/java" -cp "$OUT" org.huxley.keeper.TestMain
