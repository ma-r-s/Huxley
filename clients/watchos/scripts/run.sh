#!/usr/bin/env bash
# Build Huxley for Apple Watch, install it and launch it.
#
#   scripts/run.sh sim [args...]     headless watchOS simulator (SIM_NAME to pick a size);
#                                    saves .screenshots/<demo or latest>.png and the app log
#                                    at .build/sim.log
#   scripts/run.sh watch [args...]   your Apple Watch over Wi-Fi (unlocked, Developer Mode on,
#                                    iPhone nearby); with args, saves a screenshot from the
#                                    watch and the app's log at .build/watch.log
#   scripts/run.sh shots             every -demo state on the Ultra and the smallest watch
#
# Debug launch arguments (UserDefaults): -demo <state> puts the screen in one state with
# sample content (connecting idle hint listening thinking speaking ended playing live
# signedout quota mic); -server dev:HOST:PORT talks to a Huxley server directly; -inject time|joke
# replaces the mic with a spoken clip; -mute 1 plays nothing; -autopress <s> holds the
# screen for the clip's length after <s> seconds; -probe 1 runs the connectivity probe;
# -sheet 1 opens what was said; -quiet 1 leaves a demo with nothing said yet.
set -euo pipefail
cd "$(dirname "$0")/.."

TARGET=${1:-sim}
EXTRA=("${@:2}")
BUNDLE_ID=com.marioruiz.huxley.watchkitapp
DERIVED=.build/xcode-$TARGET
SIM_NAME=${SIM_NAME:-"Apple Watch Ultra 4 (49mm)"}

log() { printf '[run %s] %s\n' "$TARGET" "$*" >&2; }

# The name a screenshot gets: the -demo state, else "latest".
shot_name() {
    local prev="" name="latest"
    for arg in ${EXTRA[@]+"${EXTRA[@]}"}; do
        [[ "$prev" == -demo ]] && name=$arg
        prev=$arg
    done
    printf '%s' "$name"
}

[[ -d Huxley.xcodeproj ]] && [[ Huxley.xcodeproj -nt project.yml ]] || xcodegen generate --quiet

case "$TARGET" in
sim)
    SIM=$(xcrun simctl list devices available | grep -F "$SIM_NAME (" | head -1 | grep -oE '[0-9A-F-]{36}' || true)
    [[ -n "$SIM" ]] || { log "no '$SIM_NAME' simulator; run: xcodebuild -downloadPlatform watchOS"; exit 1; }
    xcrun simctl boot "$SIM" 2>/dev/null || true
    xcrun simctl bootstatus "$SIM" -b >/dev/null
    if [[ -z "${NO_BUILD:-}" ]]; then
        log "building"
        xcodebuild -project Huxley.xcodeproj -scheme Huxley -quiet \
            -destination "platform=watchOS Simulator,id=$SIM" -derivedDataPath "$DERIVED" build
    fi
    xcrun simctl install "$SIM" "$DERIVED/Build/Products/Debug-watchsimulator/Huxley.app"
    xcrun simctl privacy "$SIM" grant microphone "$BUNDLE_ID" 2>/dev/null || true
    xcrun simctl terminate "$SIM" "$BUNDLE_ID" 2>/dev/null || true
    mkdir -p .build .screenshots
    # The last run's console still writes to the log; stop it so this run's log is clean.
    pkill -f "[s]imctl launch --console-pty $SIM" 2>/dev/null || true
    SIMCTL_CHILD_OS_ACTIVITY_DT_MODE=enable xcrun simctl launch --console-pty "$SIM" "$BUNDLE_ID" ${EXTRA[@]+"${EXTRA[@]}"} >.build/sim.log 2>&1 &
    sleep "${SETTLE:-2.5}"
    SHOT=.screenshots/$(shot_name)${SHOT_SUFFIX:-}.png
    xcrun simctl io "$SIM" screenshot "$SHOT" >/dev/null 2>&1
    log "screenshot at $SHOT; app log at .build/sim.log"
    ;;
shots)
    for sim in "Apple Watch Ultra 4 (49mm)" "Apple Watch SE 3 (40mm)"; do
        suffix=-ultra
        [[ "$sim" == *40mm* ]] && suffix=-40
        first=1
        for state in connecting hint idle listening thinking speaking ended playing live signedout quota mic; do
            if [[ -n "$first" ]]; then
                SIM_NAME="$sim" SHOT_SUFFIX=$suffix "$0" sim -demo "$state"
                first=""
            else
                NO_BUILD=1 SIM_NAME="$sim" SHOT_SUFFIX=$suffix "$0" sim -demo "$state"
            fi
        done
    done
    ;;
watch)
    # devicectl lists simulators too (Reality "simulated"): only a physical watch counts.
    WATCH=$(xcrun devicectl list devices 2>/dev/null | grep -i "Watch" | grep -i "physical" \
        | grep -iv "unavailable" | head -1 | grep -oE '[0-9A-Fa-f]{8}-[0-9A-Fa-f-]+' | head -1 || true)
    if [[ -z "$WATCH" ]]; then
        log "no reachable Apple Watch: unlock it, keep the iPhone nearby, Developer Mode on"
        xcrun devicectl list devices >&2 || true
        exit 1
    fi
    log "watch $WATCH; building"
    # Any watch, not this one: xcodebuild would wait for a sleeping watch otherwise.
    xcodebuild -project Huxley.xcodeproj -scheme Huxley -quiet -allowProvisioningUpdates \
        -destination "generic/platform=watchOS" -derivedDataPath "$DERIVED" build
    log "installing over Wi-Fi (raise your wrist if the watch is asleep)"
    for attempt in 1 2 3; do
        if xcrun devicectl device install app --device "$WATCH" \
            "$DERIVED/Build/Products/Debug-watchos/Huxley.app" >/dev/null; then
            break
        fi
        [[ $attempt == 3 ]] && { log "install failed 3 times"; exit 1; }
        log "install attempt $attempt failed (watch asleep?); retrying in 5 s"
        sleep 5
    done
    [[ -n "${NO_LAUNCH:-}" ]] && { log "installed, not launched"; exit 0; }
    mkdir -p .build .screenshots
    xcrun devicectl device process launch --device "$WATCH" --terminate-existing --console \
        -e '{"OS_ACTIVITY_DT_MODE":"enable"}' "$BUNDLE_ID" \
        -- ${EXTRA[@]+"${EXTRA[@]}"} >.build/watch.log 2>&1 &
    CONSOLE=$!
    log "launched on your wrist; app log at .build/watch.log"
    if [[ ${#EXTRA[@]} -gt 0 ]]; then
        sleep "${SETTLE:-5}"
        SHOT=.screenshots/watch-$(shot_name).png
        if xcrun devicectl device capture screenshot --device "$WATCH" --destination "$SHOT" >/dev/null 2>&1; then
            log "screenshot at $SHOT"
        else
            log "screenshot failed (screen off?)"
        fi
        [[ -n "${KEEP_LOG:-}" ]] || kill "$CONSOLE" 2>/dev/null || true
    fi
    ;;
*)
    log "usage: scripts/run.sh [sim|watch|shots] [args...]"
    exit 2
    ;;
esac
