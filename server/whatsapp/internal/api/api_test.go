package api

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

const (
	ana    = "+573001234567"
	secret = "0123456789abcdef0123456789abcdef"
)

// fake is a WhatsApp account that never touches the network.
type fake struct {
	status Status
	on     bool
	err    error
	sent   [][2]string
	asked  struct {
		phone string
		since time.Time
		limit int
	}
	list []messages.Message
}

func (f *fake) Status() Status { return f.status }

func (f *fake) OnWhatsApp(context.Context, string) (bool, error) { return f.on, f.err }

func (f *fake) Send(_ context.Context, phone, text string) (Sent, error) {
	if f.err != nil {
		return Sent{}, f.err
	}
	f.sent = append(f.sent, [2]string{phone, text})
	bogota := time.FixedZone("", -5*3600)
	return Sent{ID: "ID1", At: time.Date(2026, 12, 13, 16, 5, 0, 0, bogota)}, nil
}

func (f *fake) Messages(_ context.Context, phone string, since time.Time, limit int) ([]messages.Message, error) {
	f.asked.phone, f.asked.since, f.asked.limit = phone, since, limit
	return f.list, f.err
}

func (f *fake) VoiceNote(_ context.Context, id string) ([]byte, string, error) {
	if f.err != nil {
		return nil, "", f.err
	}
	if id != "v1" {
		return nil, "", messages.ErrNotFound
	}
	return []byte("OggS"), "audio/ogg; codecs=opus", nil
}

type rig struct {
	t    *testing.T
	wa   *fake
	hub  *Hub
	url  string
	logs *bytes.Buffer
}

func newRig(t *testing.T) *rig {
	t.Helper()
	out := &bytes.Buffer{}
	log := jsonlog.New(out, slog.LevelInfo)
	wa := &fake{status: Status{Paired: true, Connected: true, Me: &Me{Phone: ana, Name: "Ana"}}, on: true}
	hub := NewHub(slog.New(slog.DiscardHandler))
	srv := httptest.NewServer(New(log, wa, hub, secret, "test"))
	t.Cleanup(srv.Close)
	return &rig{t: t, wa: wa, hub: hub, url: srv.URL, logs: out}
}

func (r *rig) do(method, path, body string) (int, string, http.Header) {
	r.t.Helper()
	req, err := http.NewRequest(method, r.url+path, strings.NewReader(body))
	if err != nil {
		r.t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+secret)
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		r.t.Fatal(err)
	}
	defer res.Body.Close()
	data, _ := io.ReadAll(res.Body)
	return res.StatusCode, strings.TrimSpace(string(data)), res.Header
}

func (r *rig) want(method, path, body string, status int, reply string) {
	r.t.Helper()
	if gotStatus, got, _ := r.do(method, path, body); gotStatus != status || got != reply {
		r.t.Errorf("%s %s %s\n got %d %s\nwant %d %s", method, path, body, gotStatus, got, status, reply)
	}
}

func TestHealthIsOpenAndSaysCallsAreOff(t *testing.T) {
	r := newRig(t)
	get := func() string {
		res, err := http.Get(r.url + "/health")
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		data, _ := io.ReadAll(res.Body)
		return strings.TrimSpace(string(data))
	}
	want := `{"paired":true,"connected":true,"me":{"phone":"+573001234567","name":"Ana"},"version":"test","calls":false}`
	if got := get(); got != want {
		t.Errorf("got %s", got)
	}
	r.wa.status = Status{}
	if got := get(); got != `{"paired":false,"connected":false,"me":null,"version":"test","calls":false}` {
		t.Errorf("unpaired: %s", got)
	}
}

func TestEverythingElseAsksForTheToken(t *testing.T) {
	r := newRig(t)
	for _, route := range []string{
		"GET /resolve?phone=%2B573001234567", "POST /messages", "GET /messages",
		"GET /messages/v1/audio", "GET /events", "POST /calls", "GET /nope",
	} {
		method, path, _ := strings.Cut(route, " ")
		for _, header := range []string{"", "Bearer ", "Bearer nope", secret} {
			req, _ := http.NewRequest(method, r.url+path, nil)
			if header != "" {
				req.Header.Set("Authorization", header)
			}
			res, err := http.DefaultClient.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			res.Body.Close()
			if res.StatusCode != http.StatusUnauthorized {
				t.Errorf("%s with %q: %d", route, header, res.StatusCode)
			}
		}
	}
}

func TestCallsAreOff(t *testing.T) {
	r := newRig(t)
	for _, route := range []string{
		"POST /calls", "POST /calls/X/answer", "POST /calls/X/reject", "POST /calls/X/hangup", "GET /calls/X/audio",
	} {
		method, path, _ := strings.Cut(route, " ")
		r.want(method, path, "", 501, `{"error":"calls_off"}`)
	}
}

func TestResolve(t *testing.T) {
	r := newRig(t)
	yes := `{"phone":"+573001234567","on_whatsapp":true}`
	r.want("GET", "/resolve?phone=%2B573001234567", "", 200, yes)
	r.want("GET", "/resolve?phone=+573001234567", "", 200, yes) // plus not escaped
	for _, bad := range []string{"", "573001234567", "%2B57300", "%2B57abc1234567", "%2B0573001234567"} {
		r.want("GET", "/resolve?phone="+bad, "", 400, `{"error":"bad_phone"}`)
	}
	r.wa.on = false
	r.want("GET", "/resolve?phone=%2B573001234567", "", 200, `{"phone":"+573001234567","on_whatsapp":false}`)
}

func TestSend(t *testing.T) {
	r := newRig(t)
	r.want("POST", "/messages", `{"to":"+573001234567","text":"ya voy, mijo"}`, 200,
		`{"id":"ID1","sent_at":"2026-12-13T21:05:00Z"}`)
	if len(r.wa.sent) != 1 || r.wa.sent[0] != [2]string{ana, "ya voy, mijo"} {
		t.Errorf("sent %v", r.wa.sent)
	}
	for body, code := range map[string]string{
		`{`:                                  "bad_json",
		`{"to":"3001234567","text":"hola"}`:  "bad_phone",
		`{"to":"+573001234567","text":"  "}`: "empty_text",
		`{"to":"+573001234567"}`:             "empty_text",
		`{"to":"+573001234567","text":"` + strings.Repeat("a", maxText+1) + `"}`: "text_too_long",
	} {
		status, got, _ := r.do("POST", "/messages", body)
		if status != 400 || got != `{"error":"`+code+`"}` {
			t.Errorf("%.40s: %d %s", body, status, got)
		}
	}
	if len(r.wa.sent) != 1 {
		t.Errorf("bad input was sent: %v", r.wa.sent[1:])
	}
	for _, leak := range []string{"ya voy", "3001234567", "Ana"} {
		if strings.Contains(r.logs.String(), leak) {
			t.Errorf("the log holds %q:\n%s", leak, r.logs)
		}
	}
}

func TestWhatsAppErrorsHaveTheirStatus(t *testing.T) {
	for _, c := range []struct {
		err    error
		status int
		code   string
	}{
		{ErrNotConnected, 503, "not_connected"},
		{ErrNotOnWhatsApp, 404, "not_on_whatsapp"},
		{ErrTimeout, 504, "timeout"},
		{context.DeadlineExceeded, 504, "timeout"},
		{errors.New("server returned error 479"), 502, "whatsapp_error"},
	} {
		r := newRig(t)
		r.wa.err = c.err
		r.want("POST", "/messages", `{"to":"+573001234567","text":"hola"}`, c.status, `{"error":"`+c.code+`"}`)
	}
}

func TestListShapeAndDefaults(t *testing.T) {
	r := newRig(t)
	r.want("GET", "/messages", "", 200, `{"messages":[]}`)
	if d := time.Since(r.wa.asked.since); r.wa.asked.phone != "" || r.wa.asked.limit != 50 ||
		d < 168*time.Hour || d > 168*time.Hour+time.Minute {
		t.Errorf("defaults: %+v", r.wa.asked)
	}
	six := 6
	r.wa.list = []messages.Message{
		{ID: "v1", Phone: ana, Name: "Ana", Kind: messages.Voice, Seconds: &six, SentAt: time.Unix(1765659900, 0).UTC()},
	}
	r.want("GET", "/messages?phone=%2B573001234567&hours=2&limit=3", "", 200,
		`{"messages":[{"id":"v1","phone":"+573001234567","name":"Ana","kind":"voice","text":"","seconds":6,`+
			`"sent_at":"2025-12-13T21:05:00Z","from_me":false,"read":false}]}`)
	if d := time.Since(r.wa.asked.since); r.wa.asked.phone != ana || r.wa.asked.limit != 3 || d > 3*time.Hour {
		t.Errorf("asked %+v", r.wa.asked)
	}
	r.want("GET", "/messages?phone=ana", "", 400, `{"error":"bad_phone"}`)
	for _, q := range []string{"hours=0", "hours=x", "limit=-1", "limit=0"} {
		r.want("GET", "/messages?"+q, "", 400, `{"error":"bad_query"}`)
	}
	if _, _, _ = r.do("GET", "/messages?hours=99999999999999&limit=99999", ""); r.wa.asked.limit != maxLimit ||
		time.Since(r.wa.asked.since) > messages.Keep+time.Minute {
		t.Errorf("no bound: %+v", r.wa.asked)
	}
}

func TestVoiceNote(t *testing.T) {
	r := newRig(t)
	status, body, header := r.do("GET", "/messages/v1/audio", "")
	if status != 200 || body != "OggS" || header.Get("Content-Type") != "audio/ogg" {
		t.Errorf("%d %q %s", status, body, header.Get("Content-Type"))
	}
	r.want("GET", "/messages/t1/audio", "", 404, `{"error":"not_found"}`)
}

func (r *rig) listen() (*websocket.Conn, func() string) {
	r.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	r.t.Cleanup(cancel)
	conn, _, err := websocket.Dial(ctx, r.url+"/events", &websocket.DialOptions{
		HTTPHeader: http.Header{"Authorization": {"Bearer " + secret}},
	})
	if err != nil {
		r.t.Fatal(err)
	}
	r.t.Cleanup(func() { _ = conn.CloseNow() })
	return conn, func() string {
		r.t.Helper()
		kind, data, err := conn.Read(ctx)
		if err != nil || kind != websocket.MessageText {
			r.t.Fatalf("read: %v %v", kind, err)
		}
		return string(data)
	}
}

func TestEventsReachEveryClientAsOneObjectPerFrame(t *testing.T) {
	r := newRig(t)
	_, first := r.listen()
	_, second := r.listen()
	for _, next := range []func() string{first, second} {
		if got := next(); got != `{"type":"connection","connected":true}` {
			t.Errorf("on connecting: %s", got)
		}
	}
	r.hub.Publish(MessageEvent(messages.Message{ID: "m1", Phone: ana, Kind: messages.Text, Text: "hola",
		SentAt: time.Unix(1765659900, 0).UTC()}))
	r.hub.Publish(ConnectionEvent(false))
	r.hub.Publish(LoggedOutEvent())
	for _, next := range []func() string{first, second} {
		for _, want := range []string{
			`{"type":"message","message":{"id":"m1","phone":"+573001234567","name":"","kind":"text","text":"hola",` +
				`"seconds":null,"sent_at":"2025-12-13T21:05:00Z","from_me":false,"read":false}}`,
			`{"type":"connection","connected":false}`,
			`{"type":"logged_out"}`,
		} {
			if got := next(); got != want {
				t.Errorf("got  %s\nwant %s", got, want)
			}
		}
	}
}

func TestAClientThatStopsReadingIsCutOffWithoutBlocking(t *testing.T) {
	hub := NewHub(slog.New(slog.DiscardHandler))
	stuck, alive := hub.subscribe(), hub.subscribe()
	for range backlog + 1 {
		hub.Publish(ConnectionEvent(true))
		<-alive
	}
	if len(hub.subs) != 1 {
		t.Errorf("%d clients left", len(hub.subs))
	}
	n := 0
	for range stuck {
		n++
	}
	if n != backlog {
		t.Errorf("the stuck client had %d events", n)
	}
	hub.unsubscribe(stuck) // what its handler does on the way out
}

func TestOnlyLoopbackIsServed(t *testing.T) {
	for _, addr := range []string{"0.0.0.0:0", ":0", "[::]:0", "192.168.1.5:0", "100.64.0.1:0", "example.com:0", "8775"} {
		if ln, err := Listen(addr); err == nil {
			ln.Close()
			t.Errorf("listens on %s", addr)
		}
	}
	for _, addr := range []string{"127.0.0.1:0", "localhost:0"} {
		ln, err := Listen(addr)
		if err != nil {
			t.Errorf("%s: %v", addr, err)
			continue
		}
		ln.Close()
	}
}

func TestTokenIsMadeOnceAndPrivate(t *testing.T) {
	path := filepath.Join(t.TempDir(), "token")
	first, err := Token(path)
	if err != nil || len(first) != 64 {
		t.Fatalf("%q, %v", first, err)
	}
	if err := os.Chmod(path, 0o644); err != nil {
		t.Fatal(err)
	}
	again, err := Token(path)
	if err != nil || again != first {
		t.Errorf("second read: %q, %v", again, err)
	}
	info, _ := os.Stat(path)
	if info.Mode().Perm() != 0o600 {
		t.Errorf("mode %v", info.Mode())
	}
	if err := os.WriteFile(path, []byte("\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := Token(path); err == nil {
		t.Error("an empty token file was accepted")
	}
}
