package jsonlog

import (
	"bytes"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
)

func TestLinesAreJSONEventsWithoutFullNumbers(t *testing.T) {
	var out bytes.Buffer
	log := New(&out, slog.LevelInfo)
	log.Info("whatsapp.message_in", "phone_tail", Tail("+573001234567"))
	log.Warn("whatsapp.send", Err(errors.New(
		`bad node <message notify="Ana"/>: no LID for 573001234567@s.whatsapp.net at https://mmg.whatsapp.net/v/t62.7117-24/a?oh=secret`)))

	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 2 {
		t.Fatalf("want 2 lines, got %d", len(lines))
	}
	for _, line := range lines {
		var rec map[string]any
		if err := json.Unmarshal([]byte(line), &rec); err != nil {
			t.Fatalf("not JSON: %v", err)
		}
		for _, key := range []string{"timestamp", "level", "event"} {
			if rec[key] == nil {
				t.Errorf("line has no %q: %s", key, line)
			}
		}
	}
	for _, leak := range []string{"3001234567", "secret", "mmg.whatsapp.net", "Ana"} {
		if strings.Contains(out.String(), leak) {
			t.Errorf("log leaks %q: %s", leak, out.String())
		}
	}
	if !strings.Contains(out.String(), `"phone_tail":"67"`) {
		t.Errorf("no phone tail: %s", out.String())
	}
}

func TestScrubBoundsQuotedStanzas(t *testing.T) {
	if got := Scrub(strings.Repeat("x", 5000)); len(got) > maxErr+3 {
		t.Errorf("%d bytes", len(got))
	}
}
