package api

import (
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"sync"
	"time"

	"github.com/coder/websocket"

	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

// The events on /events, one JSON object per frame.
type (
	messageEvent struct {
		Type    string           `json:"type"`
		Message messages.Message `json:"message"`
	}
	connectionEvent struct {
		Type      string `json:"type"`
		Connected bool   `json:"connected"`
	}
	loggedOutEvent struct {
		Type string `json:"type"`
	}
)

// MessageEvent says a message came in, or went out from another device.
func MessageEvent(m messages.Message) any { return messageEvent{"message", m} }

// ConnectionEvent says the link to WhatsApp came up or went down.
func ConnectionEvent(connected bool) any { return connectionEvent{"connection", connected} }

// LoggedOutEvent says the account unlinked this device: it has to be paired again.
func LoggedOutEvent() any { return loggedOutEvent{"logged_out"} }

// backlog is how many events a client may fall behind before it is cut off. It
// then reconnects and reads what it missed from GET /messages.
const backlog = 256

const (
	pingEvery  = 20 * time.Second
	writeLimit = 5 * time.Second
)

// Hub passes events to every client of /events.
type Hub struct {
	log  *slog.Logger
	mu   sync.Mutex
	subs map[chan []byte]struct{}
}

// NewHub returns a hub with no clients.
func NewHub(log *slog.Logger) *Hub {
	return &Hub{log: log, subs: map[chan []byte]struct{}{}}
}

// Publish sends an event to every client. It never blocks.
func (h *Hub) Publish(event any) {
	frame, err := json.Marshal(event)
	if err != nil {
		h.log.Error("whatsapp.events.bad_event", jsonlog.Err(err))
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	for sub := range h.subs {
		select {
		case sub <- frame:
		default:
			delete(h.subs, sub)
			close(sub)
			h.log.Warn("whatsapp.events.client_too_slow", "backlog", backlog)
		}
	}
}

func (h *Hub) subscribe() chan []byte {
	sub := make(chan []byte, backlog)
	h.mu.Lock()
	defer h.mu.Unlock()
	h.subs[sub] = struct{}{}
	return sub
}

func (h *Hub) unsubscribe(sub chan []byte) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if _, ok := h.subs[sub]; ok {
		delete(h.subs, sub)
		close(sub)
	}
}

func (s *server) events(w http.ResponseWriter, r *http.Request) {
	conn, err := websocket.Accept(w, r, nil)
	if err != nil {
		s.log.Warn("whatsapp.events.refused", jsonlog.Err(err))
		return
	}
	defer conn.CloseNow()
	ctx := conn.CloseRead(r.Context()) // the client has nothing to say here

	sub := s.hub.subscribe()
	defer s.hub.unsubscribe(sub)
	s.log.Info("whatsapp.events.open")
	defer s.log.Info("whatsapp.events.closed")

	// The state of things first, so a client never has to guess it.
	first, _ := json.Marshal(ConnectionEvent(s.wa.Status().Connected))
	if write(ctx, conn, first) != nil {
		return
	}
	ping := time.NewTicker(pingEvery)
	defer ping.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case frame, ok := <-sub:
			if !ok {
				_ = conn.Close(websocket.StatusTryAgainLater, "too slow")
				return
			}
			if write(ctx, conn, frame) != nil {
				return
			}
		case <-ping.C:
			pingCtx, cancel := context.WithTimeout(ctx, writeLimit)
			err := conn.Ping(pingCtx)
			cancel()
			if err != nil {
				return
			}
		}
	}
}

func write(ctx context.Context, conn *websocket.Conn, frame []byte) error {
	ctx, cancel := context.WithTimeout(ctx, writeLimit)
	defer cancel()
	return conn.Write(ctx, websocket.MessageText, frame)
}
