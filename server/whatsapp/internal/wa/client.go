// Package wa is the WhatsApp side: one linked device on hypermeow (a fork of
// whatsmeow), kept connected, with its 1:1 messages stored and announced.
package wa

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"time"

	whatsmeow "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/proto/waCompanionReg"
	"github.com/polymorfa/hypermeow/proto/waE2E"
	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
	waLog "github.com/polymorfa/hypermeow/util/log"
	"google.golang.org/protobuf/proto"

	"huxley/whatsapp/internal/api"
	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

// Client is the linked account.
type Client struct {
	log     *slog.Logger
	dir     string
	publish func(event any)
	store   *messages.Store
	session *sqlstore.Container
	wa      *whatsmeow.Client
	latest  func(context.Context) (*store.WAVersionContainer, error)

	// down carries the reason a connection ended to Run.
	down chan ending

	mu        sync.Mutex
	paired    bool
	connected bool
	me        api.Me
}

// Open loads the session in dir. It does not connect: Run does.
func Open(ctx context.Context, log *slog.Logger, dir string, msgs *messages.Store, publish func(event any)) (*Client, error) {
	store.DeviceProps.Os = proto.String("Huxley")
	store.DeviceProps.PlatformType = waCompanionReg.DeviceProps_CHROME.Enum()

	path := filepath.Join(dir, "session.db")
	session, err := sqlstore.New(ctx, "sqlite",
		"file:"+path+"?_pragma=foreign_keys(1)&_pragma=busy_timeout(10000)", libLog{log, "session"})
	if err != nil {
		return nil, fmt.Errorf("open session: %w", err)
	}
	if err := os.Chmod(path, 0o600); err != nil {
		return nil, errors.Join(err, session.Close())
	}
	device, err := session.GetFirstDevice(ctx)
	if err != nil {
		return nil, errors.Join(fmt.Errorf("load device: %w", err), session.Close())
	}
	return newClient(log, dir, session, device, msgs, publish), nil
}

func newClient(log *slog.Logger, dir string, session *sqlstore.Container, device *store.Device,
	msgs *messages.Store, publish func(event any)) *Client {
	c := &Client{
		log: log, dir: dir, publish: publish, store: msgs, session: session,
		wa:   whatsmeow.NewClient(device, libLog{log, "client"}),
		down: make(chan ending, 8),
	}
	c.latest = func(ctx context.Context) (*store.WAVersionContainer, error) {
		return whatsmeow.GetLatestVersion(ctx, &http.Client{Timeout: versionTimeout})
	}
	// Run reconnects: the library would do it without looking up the version.
	c.wa.EnableAutoReconnect = false
	c.wa.DisableLoginAutoReconnect = true
	if id := device.GetJID(); !id.IsEmpty() {
		c.paired = true
		c.me = api.Me{Phone: "+" + id.User, Name: device.PushName}
	}
	c.wa.AddEventHandler(c.handle)
	return c
}

// Close disconnects and closes the session. The message store is the caller's.
func (c *Client) Close() error {
	c.wa.Disconnect()
	return c.session.Close()
}

// Status is the state of the link.
func (c *Client) Status() api.Status {
	c.mu.Lock()
	defer c.mu.Unlock()
	st := api.Status{Paired: c.paired, Connected: c.connected}
	if c.paired {
		me := c.me
		st.Me = &me
	}
	return st
}

func (c *Client) setConnected(connected bool) {
	c.mu.Lock()
	changed := c.connected != connected
	c.connected = connected
	c.mu.Unlock()
	if changed {
		c.publish(api.ConnectionEvent(connected))
	}
}

// OnWhatsApp asks WhatsApp whether a phone has an account.
func (c *Client) OnWhatsApp(ctx context.Context, phone string) (bool, error) {
	jid, err := c.lookUp(ctx, phone)
	return !jid.IsEmpty(), err
}

// lookUp returns the JID WhatsApp knows a phone by, empty when it has no account.
func (c *Client) lookUp(ctx context.Context, phone string) (types.JID, error) {
	if !c.Status().Connected {
		return types.EmptyJID, api.ErrNotConnected
	}
	found, err := c.wa.IsOnWhatsApp(ctx, []string{phone})
	if err != nil {
		return types.EmptyJID, translate(err)
	}
	for _, user := range found {
		if !user.IsIn {
			continue
		}
		// Some countries have numbers WhatsApp writes another way.
		if user.PhoneNumber.Server == types.DefaultUserServer {
			return user.PhoneNumber.ToNonAD(), nil
		}
		return phoneJID(phone), nil
	}
	return types.EmptyJID, nil
}

// ackTimeout is how long WhatsApp has to confirm a sent message.
const ackTimeout = 20 * time.Second

// Send sends a text and keeps it. After api.ErrTimeout it may still arrive.
func (c *Client) Send(ctx context.Context, phone, text string) (api.Sent, error) {
	if !c.Status().Connected {
		return api.Sent{}, api.ErrNotConnected
	}
	to := phoneJID(phone)
	// Whoever has a LID here has been met on WhatsApp: no need to ask again.
	if lid, err := c.wa.Store.LIDs.GetLIDForPN(ctx, to); err != nil || lid.IsEmpty() {
		if to, err = c.lookUp(ctx, phone); err != nil {
			return api.Sent{}, err
		} else if to.IsEmpty() {
			return api.Sent{}, api.ErrNotOnWhatsApp
		}
	}
	res, err := c.wa.SendMessage(ctx, to, &waE2E.Message{Conversation: proto.String(text)},
		whatsmeow.SendRequestExtra{Timeout: ackTimeout})
	var dropped *whatsmeow.DisconnectedError
	if errors.As(err, &dropped) {
		// It left and the link went before the answer: it may have arrived,
		// and "no connection, try again" would send it twice.
		return api.Sent{}, fmt.Errorf("%w: %w", api.ErrTimeout, err)
	}
	if err != nil {
		return api.Sent{}, translate(err)
	}
	at := res.Timestamp
	if at.IsZero() {
		at = time.Now()
	}
	// It is sent: failing to keep a copy must not read as a failure to send.
	if _, err := c.store.Add(context.WithoutCancel(ctx), messages.Message{
		ID: res.ID, Phone: phone, Name: c.nameOf(ctx, phone), Kind: messages.Text, Text: text, SentAt: at, FromMe: true,
	}, nil); err != nil {
		c.log.Error("whatsapp.store_failed", "id", res.ID, jsonlog.Err(err))
	}
	return api.Sent{ID: res.ID, At: at}, nil
}

// Messages lists what is kept, with the names the address book has now.
func (c *Client) Messages(ctx context.Context, phone string, since time.Time, limit int) ([]messages.Message, error) {
	list, err := c.store.List(ctx, phone, since, limit)
	if err != nil {
		return nil, err
	}
	names := map[string]string{}
	for i := range list {
		m := &list[i]
		name, known := names[m.Phone]
		if !known {
			name = c.nameOf(ctx, m.Phone)
			names[m.Phone] = name
		}
		if name != "" {
			m.Name = name
		}
	}
	return list, nil
}

// VoiceNote downloads a voice note from WhatsApp's servers.
func (c *Client) VoiceNote(ctx context.Context, id string) ([]byte, string, error) {
	raw, err := c.store.Voice(ctx, id)
	if err != nil {
		return nil, "", err
	}
	var note waE2E.AudioMessage
	if err := proto.Unmarshal(raw, &note); err != nil {
		return nil, "", fmt.Errorf("read voice note: %w", err)
	}
	if !c.Status().Connected {
		return nil, "", api.ErrNotConnected
	}
	data, err := c.wa.Download(ctx, &note)
	for _, gone := range []error{
		whatsmeow.ErrMediaDownloadFailedWith403, whatsmeow.ErrMediaDownloadFailedWith404,
		whatsmeow.ErrMediaDownloadFailedWith410, whatsmeow.ErrNoURLPresent,
	} {
		if errors.Is(err, gone) {
			return nil, "", fmt.Errorf("%w: WhatsApp no longer has it", messages.ErrNotFound)
		}
	}
	if err != nil {
		return nil, "", translate(err)
	}
	return data, note.GetMimetype(), nil
}

// translate turns the library's errors into the API's.
func translate(err error) error {
	var dropped *whatsmeow.DisconnectedError
	switch {
	case err == nil:
		return nil
	case errors.Is(err, whatsmeow.ErrNotConnected), errors.Is(err, whatsmeow.ErrNotLoggedIn), errors.As(err, &dropped):
		return fmt.Errorf("%w: %w", api.ErrNotConnected, err)
	case errors.Is(err, whatsmeow.ErrMessageTimedOut), errors.Is(err, whatsmeow.ErrIQTimedOut),
		errors.Is(err, context.DeadlineExceeded):
		return fmt.Errorf("%w: %w", api.ErrTimeout, err)
	}
	return err
}

// libLog passes the library's warnings on without their arguments, which are
// phone numbers, names and whole stanzas. Errors stay, scrubbed.
type libLog struct {
	log    *slog.Logger
	module string
}

func (l libLog) line(level slog.Level, msg string, args []any) {
	fields := []any{"module", l.module, "msg", msg}
	for _, arg := range args {
		if err, ok := arg.(error); ok {
			fields = append(fields, jsonlog.Err(err))
			break
		}
	}
	l.log.Log(context.Background(), level, "whatsapp.lib", fields...)
}

func (l libLog) Errorf(msg string, args ...any) { l.line(slog.LevelError, msg, args) }
func (l libLog) Warnf(msg string, args ...any)  { l.line(slog.LevelWarn, msg, args) }
func (l libLog) Infof(string, ...any)           {}
func (l libLog) Debugf(string, ...any)          {}

// Sub names a part of the library.
func (l libLog) Sub(module string) waLog.Logger { return libLog{l.log, l.module + "/" + module} }
