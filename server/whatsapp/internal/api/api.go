// Package api is the service's localhost face: HTTP for requests, a WebSocket
// for what happens meanwhile.
package api

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"log/slog"
	"mime"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"

	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

// What can go wrong on WhatsApp's side of a request.
var (
	ErrNotConnected  = errors.New("not connected to WhatsApp")
	ErrNotOnWhatsApp = errors.New("that number is not on WhatsApp")
	ErrTimeout       = errors.New("WhatsApp did not answer in time")
)

// Me is the linked account.
type Me struct {
	Phone string `json:"phone"`
	Name  string `json:"name"`
}

// Status is the state of the link.
type Status struct {
	Paired    bool
	Connected bool
	Me        *Me
}

// Sent is a message WhatsApp took.
type Sent struct {
	ID string    `json:"id"`
	At time.Time `json:"sent_at"`
}

// WhatsApp is the account this API speaks for. Phones are E.164 with the plus.
type WhatsApp interface {
	Status() Status
	OnWhatsApp(ctx context.Context, phone string) (bool, error)
	Send(ctx context.Context, phone, text string) (Sent, error)
	Messages(ctx context.Context, phone string, since time.Time, limit int) ([]messages.Message, error)
	// VoiceNote downloads a voice note: its audio and its MIME type.
	VoiceNote(ctx context.Context, id string) ([]byte, string, error)
}

const (
	resolveTimeout = 15 * time.Second
	sendTimeout    = 30 * time.Second
	audioTimeout   = 45 * time.Second

	maxBody  = 256 << 10
	maxText  = 65536 // characters, WhatsApp's own limit
	maxLimit = 500
)

type server struct {
	log     *slog.Logger
	wa      WhatsApp
	hub     *Hub
	token   string
	version string
}

// New returns the API. Everything but /health asks for the token.
func New(log *slog.Logger, wa WhatsApp, hub *Hub, token, version string) http.Handler {
	s := &server{log: log, wa: wa, hub: hub, token: token, version: version}
	private := http.NewServeMux()
	private.HandleFunc("GET /resolve", s.resolve)
	private.HandleFunc("POST /messages", s.send)
	private.HandleFunc("GET /messages", s.list)
	private.HandleFunc("GET /messages/{id}/audio", s.audio)
	private.HandleFunc("GET /events", s.events)
	private.HandleFunc("/calls", callsOff)
	private.HandleFunc("/calls/", callsOff)

	public := http.NewServeMux()
	public.HandleFunc("GET /health", s.health)
	public.Handle("/", s.authorized(private))
	return public
}

func (s *server) authorized(next http.Handler) http.Handler {
	want := []byte("Bearer " + s.token)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if s.token == "" || subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), want) != 1 {
			s.log.Warn("whatsapp.http.unauthorized", "method", r.Method)
			fail(w, http.StatusUnauthorized, "unauthorized")
			return
		}
		next.ServeHTTP(w, r)
	})
}

// callsOff answers for voice calls, which this build does not have.
func callsOff(w http.ResponseWriter, _ *http.Request) {
	fail(w, http.StatusNotImplemented, "calls_off")
}

func (s *server) health(w http.ResponseWriter, _ *http.Request) {
	st := s.wa.Status()
	reply(w, http.StatusOK, struct {
		Paired    bool   `json:"paired"`
		Connected bool   `json:"connected"`
		Me        *Me    `json:"me"`
		Version   string `json:"version"`
		Calls     bool   `json:"calls"`
	}{st.Paired, st.Connected, st.Me, s.version, false})
}

func (s *server) resolve(w http.ResponseWriter, r *http.Request) {
	phone, ok := queryPhone(r)
	if !ok {
		fail(w, http.StatusBadRequest, "bad_phone")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), resolveTimeout)
	defer cancel()
	on, err := s.wa.OnWhatsApp(ctx, phone)
	if err != nil {
		s.failed(w, "whatsapp.resolve_failed", err, "phone_tail", jsonlog.Tail(phone))
		return
	}
	reply(w, http.StatusOK, struct {
		Phone string `json:"phone"`
		On    bool   `json:"on_whatsapp"`
	}{phone, on})
}

func (s *server) send(w http.ResponseWriter, r *http.Request) {
	var req struct {
		To   string `json:"to"`
		Text string `json:"text"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxBody)).Decode(&req); err != nil {
		fail(w, http.StatusBadRequest, "bad_json")
		return
	}
	switch {
	case !phonePattern.MatchString(req.To):
		fail(w, http.StatusBadRequest, "bad_phone")
		return
	case strings.TrimSpace(req.Text) == "":
		fail(w, http.StatusBadRequest, "empty_text")
		return
	case len([]rune(req.Text)) > maxText:
		fail(w, http.StatusBadRequest, "text_too_long")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), sendTimeout)
	defer cancel()
	start := time.Now()
	sent, err := s.wa.Send(ctx, req.To, req.Text)
	if err != nil {
		s.failed(w, "whatsapp.send_failed", err, "phone_tail", jsonlog.Tail(req.To), "ms", time.Since(start).Milliseconds())
		return
	}
	s.log.Info("whatsapp.send", "id", sent.ID, "phone_tail", jsonlog.Tail(req.To),
		"chars", len([]rune(req.Text)), "ms", time.Since(start).Milliseconds())
	sent.At = sent.At.UTC()
	reply(w, http.StatusOK, sent)
}

func (s *server) list(w http.ResponseWriter, r *http.Request) {
	phone := ""
	if r.URL.Query().Get("phone") != "" {
		var ok bool
		if phone, ok = queryPhone(r); !ok {
			fail(w, http.StatusBadRequest, "bad_phone")
			return
		}
	}
	hours, okHours := queryInt(r, "hours", 168)
	limit, okLimit := queryInt(r, "limit", 50)
	if !okHours || !okLimit {
		fail(w, http.StatusBadRequest, "bad_query")
		return
	}
	// Nothing is older than Keep, and the bound keeps the hours from overflowing.
	hours = min(hours, int(messages.Keep/time.Hour))
	since := time.Now().Add(-time.Duration(hours) * time.Hour)
	list, err := s.wa.Messages(r.Context(), phone, since, min(limit, maxLimit))
	if err != nil {
		s.log.Error("whatsapp.list_failed", jsonlog.Err(err))
		fail(w, http.StatusInternalServerError, "internal")
		return
	}
	if list == nil {
		list = []messages.Message{}
	}
	reply(w, http.StatusOK, map[string]any{"messages": list})
}

func (s *server) audio(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), audioTimeout)
	defer cancel()
	id := r.PathValue("id")
	data, kind, err := s.wa.VoiceNote(ctx, id)
	if err != nil {
		s.failed(w, "whatsapp.audio_failed", err, "id", id)
		return
	}
	s.log.Info("whatsapp.audio", "id", id, "bytes", len(data))
	// "audio/ogg; codecs=opus" is served as plain audio/ogg.
	if base, _, err := mime.ParseMediaType(kind); err == nil {
		kind = base
	} else {
		kind = "audio/ogg"
	}
	w.Header().Set("Content-Type", kind)
	w.Header().Set("Content-Length", strconv.Itoa(len(data)))
	_, _ = w.Write(data)
}

// failed answers for an error from WhatsApp and logs it.
func (s *server) failed(w http.ResponseWriter, event string, err error, fields ...any) {
	status, code := http.StatusBadGateway, "whatsapp_error"
	switch {
	case errors.Is(err, ErrNotConnected):
		status, code = http.StatusServiceUnavailable, "not_connected"
	case errors.Is(err, ErrNotOnWhatsApp):
		status, code = http.StatusNotFound, "not_on_whatsapp"
	case errors.Is(err, messages.ErrNotFound):
		status, code = http.StatusNotFound, "not_found"
	case errors.Is(err, ErrTimeout), errors.Is(err, context.DeadlineExceeded):
		status, code = http.StatusGatewayTimeout, "timeout"
	}
	s.log.Warn(event, append(fields, "code", code, jsonlog.Err(err))...)
	fail(w, status, code)
}

var phonePattern = regexp.MustCompile(`^\+[1-9]\d{6,14}$`)

// queryPhone reads ?phone=. An unescaped plus arrives as a space: it counts.
func queryPhone(r *http.Request) (string, bool) {
	phone := r.URL.Query().Get("phone")
	if strings.HasPrefix(phone, " ") {
		phone = "+" + phone[1:]
	}
	return phone, phonePattern.MatchString(phone)
}

// queryInt reads a positive number, or the default when it is not there.
func queryInt(r *http.Request, name string, def int) (int, bool) {
	raw := r.URL.Query().Get(name)
	if raw == "" {
		return def, true
	}
	n, err := strconv.Atoi(raw)
	return n, err == nil && n > 0
}

func fail(w http.ResponseWriter, status int, code string) {
	reply(w, status, map[string]string{"error": code})
}

func reply(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
