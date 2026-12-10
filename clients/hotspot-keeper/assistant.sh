#!/usr/bin/env bash
# Assistant mode (T1.67): who answers a hold of the power button on the
# phone plugged in over USB.
#   ./assistant.sh on       Huxley (this app's AssistService)
#   ./assistant.sh off      Gemini again, exactly as before
#   ./assistant.sh status   who holds the role now
# `on` also grants what talking needs (mic, contacts, calls). The app must be
# installed first (install.sh). Both directions survive restarts.
set -euo pipefail

P=org.huxley.keeper
GOOGLE=com.google.android.googlequicksearchbox
ROLE=android.app.role.ASSISTANT

sh() { adb shell "$@" | tr -d '\r'; }

case "${1:-status}" in
  on)
    for perm in RECORD_AUDIO READ_CONTACTS CALL_PHONE; do
      sh pm grant $P android.permission.$perm
    done
    sh cmd role add-role-holder $ROLE $P
    ;;
  off)
    sh cmd role add-role-holder $ROLE $GOOGLE
    ;;
  status) ;;
  *) echo "usage: $0 on|off|status" >&2; exit 2 ;;
esac

echo "== assistant: $(sh cmd role get-role-holders $ROLE)"
echo "   voice_interaction_service=$(sh settings get secure voice_interaction_service)"
echo "   long_press_power_key=$(sh settings get system long_press_power_key)"
