// Package jsonlog writes one JSON line per event and keeps personal data out of
// them: no message text, no names, no full phone numbers.
package jsonlog

import (
	"io"
	"log/slog"
	"regexp"
	"strings"
	"time"
)

// New returns a logger in the shape the rest of Huxley writes: "timestamp"
// (UTC), "level" (lower case), "event" (namespaced), then the fields.
func New(w io.Writer, level slog.Level) *slog.Logger {
	return slog.New(slog.NewJSONHandler(w, &slog.HandlerOptions{
		Level: level,
		ReplaceAttr: func(groups []string, a slog.Attr) slog.Attr {
			if len(groups) > 0 {
				return a
			}
			switch a.Key {
			case slog.TimeKey:
				return slog.String("timestamp", a.Value.Time().UTC().Format(time.RFC3339Nano))
			case slog.LevelKey:
				return slog.String("level", strings.ToLower(a.Value.String()))
			case slog.MessageKey:
				a.Key = "event"
			}
			return a
		},
	}))
}

// Tail is the only part of a phone number a log line may hold: its last two
// digits.
func Tail(phone string) string {
	if len(phone) < 4 {
		return ""
	}
	return phone[len(phone)-2:]
}

var (
	urls      = regexp.MustCompile(`(?i)\b(?:https?|wss?)://\S+`)
	mediaPath = regexp.MustCompile(`/v/\S+`)
	quoted    = regexp.MustCompile(`"[^"]*"`)
	digitRuns = regexp.MustCompile(`\d{5,}`)
)

// maxErr bounds an error text: some library errors quote a whole stanza.
const maxErr = 300

// Scrub makes a library's error text safe to log: URLs go (media links carry
// access tokens), so does anything quoted (names sit in stanza attributes), and
// every long run of digits (phones, LIDs) keeps its last two.
func Scrub(s string) string {
	s = urls.ReplaceAllString(s, "<url>")
	s = mediaPath.ReplaceAllString(s, "<path>")
	s = quoted.ReplaceAllString(s, `"..."`)
	s = digitRuns.ReplaceAllStringFunc(s, func(d string) string { return "*" + d[len(d)-2:] })
	if len(s) > maxErr {
		s = strings.ToValidUTF8(s[:maxErr], "") + "..."
	}
	return s
}

// Err is the "error" field of a log line, scrubbed.
func Err(err error) slog.Attr {
	if err == nil {
		return slog.String("error", "")
	}
	return slog.String("error", Scrub(err.Error()))
}
