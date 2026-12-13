package wa

import (
	"context"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/types/events"

	"huxley/whatsapp/internal/api"
	"huxley/whatsapp/internal/jsonlog"
)

// cause is why a connection ended. It sets how long to wait before the next.
type cause int

const (
	dropped   cause = iota // the network or the server closed it, or it never opened
	replaced               // another client took this session
	refused                // WhatsApp refused the login for a reason that may pass
	outdated               // WhatsApp refused the web version
	banned                 // the account is banned for a while
	loggedOut              // the account unlinked this device
)

var causeNames = [...]string{"dropped", "replaced", "refused", "outdated", "banned", "logged_out"}

func (c cause) String() string { return causeNames[c] }

type ending struct {
	why    cause
	expire time.Duration // for banned: what is left of it
}

// waits are the first and the longest wait after each cause.
var waits = map[cause][2]time.Duration{
	dropped:  {2 * time.Second, 2 * time.Minute},
	replaced: {30 * time.Second, 10 * time.Minute},
	refused:  {time.Minute, 30 * time.Minute},
	outdated: {2 * time.Minute, time.Hour},
	banned:   {time.Hour, 6 * time.Hour},
}

// steady is how long a connection has to last for the waits to start over.
const steady = time.Minute

// backoff doubles the wait while the same thing keeps happening.
type backoff struct {
	last cause
	wait time.Duration
}

func (b *backoff) next(end ending, lasted time.Duration) time.Duration {
	limits := waits[end.why]
	if b.wait == 0 || end.why != b.last || lasted >= steady {
		b.wait = limits[0]
	} else {
		b.wait = min(2*b.wait, limits[1])
	}
	b.last = end.why
	return max(b.wait, end.expire)
}

// loginTimeout is how long an open connection has to be let in.
const loginTimeout = 90 * time.Second

// Run keeps the account connected until ctx ends or the account unlinks this
// device. Without a linked device it returns at once.
func (c *Client) Run(ctx context.Context) {
	if !c.Status().Paired {
		c.log.Warn("whatsapp.not_paired", "hint", "no linked device in session.db")
		return
	}
	var retry backoff
	for ctx.Err() == nil {
		c.useLatestVersion(ctx)
		end, lasted := c.connection(ctx)
		c.setConnected(false)
		if ctx.Err() != nil {
			return
		}
		if end.why == loggedOut {
			c.mu.Lock()
			c.paired = false
			c.mu.Unlock()
			c.log.Error("whatsapp.logged_out", "hint", "the phone unlinked this device: it has to be linked again")
			c.publish(api.LoggedOutEvent())
			return
		}
		wait := retry.next(end, lasted)
		c.log.Info("whatsapp.reconnect", "cause", end.why.String(), "lasted_s", int(lasted.Seconds()), "wait_s", int(wait.Seconds()))
		select {
		case <-ctx.Done():
		case <-time.After(wait):
		}
	}
}

// connection opens one connection and stays with it to its end.
func (c *Client) connection(ctx context.Context) (ending, time.Duration) {
	for len(c.down) > 0 { // what is left of the one before
		<-c.down
	}
	if err := c.wa.ConnectContext(ctx); err != nil {
		c.log.Warn("whatsapp.connect_failed", jsonlog.Err(err))
		return ending{why: dropped}, 0
	}
	defer c.wa.Disconnect()
	start := time.Now()
	login := time.NewTimer(loginTimeout)
	defer login.Stop()
	for {
		select {
		case <-ctx.Done():
			return ending{}, time.Since(start)
		case end := <-c.down:
			return end, time.Since(start)
		case <-login.C:
			if !c.Status().Connected {
				c.log.Warn("whatsapp.login_timeout", "after_s", int(loginTimeout.Seconds()))
				return ending{why: dropped}, 0
			}
		}
	}
}

func (c *Client) ended(end ending) {
	select {
	case c.down <- end:
	default: // Run already has more than enough reasons to reconnect
	}
}

// maxPingFailures is how many pings in a row may fail, one every 20 to 40 s,
// before the connection counts as dead.
const maxPingFailures = 4

// handleConnection takes the events about the connection itself.
func (c *Client) handleConnection(evt any) {
	switch evt := evt.(type) {
	case *events.Connected:
		if !c.wa.IsConnected() {
			return // a late word about a connection that is gone
		}
		c.log.Info("whatsapp.connected", "web_version", store.GetWAVersion().String())
		c.setConnected(true)
	case *events.OfflineSyncCompleted:
		c.log.Info("whatsapp.offline_sync", "events", evt.Count)
	case *events.Disconnected, *events.ManualLoginReconnect:
		c.log.Warn("whatsapp.disconnected")
		c.ended(ending{why: dropped})
	case *events.KeepAliveTimeout:
		c.log.Warn("whatsapp.ping_failed", "in_a_row", evt.ErrorCount)
		if evt.ErrorCount >= maxPingFailures {
			c.ended(ending{why: dropped})
		}
	case *events.StreamReplaced:
		c.log.Warn("whatsapp.replaced", "hint", "another client connected with this same session")
		c.ended(ending{why: replaced})
	case *events.StreamError:
		c.log.Warn("whatsapp.stream_error", "code", evt.Code)
		c.ended(ending{why: dropped})
	case *events.ClientOutdated:
		c.log.Error("whatsapp.client_outdated", "web_version", store.GetWAVersion().String(),
			"hint", "WhatsApp refuses this web version. The current one is looked up before the next try; if this keeps coming, update hypermeow")
		c.ended(ending{why: outdated})
	case *events.TemporaryBan:
		c.log.Error("whatsapp.banned", "code", int(evt.Code), "expires_s", int(evt.Expire.Seconds()))
		c.ended(ending{why: banned, expire: evt.Expire})
	case *events.ConnectFailure:
		c.log.Error("whatsapp.login_refused", "code", int(evt.Reason))
		c.ended(ending{why: refused})
	case *events.LoggedOut:
		c.ended(ending{why: loggedOut})
	}
}

// versionTimeout bounds the lookup of the web version.
const versionTimeout = 15 * time.Second

// useLatestVersion presents this client as the WhatsApp Web that is current
// today: with the version built into the library, WhatsApp refuses the login
// (405). When the lookup fails it goes on with the last one that was found.
func (c *Client) useLatestVersion(ctx context.Context) {
	path := filepath.Join(c.dir, "web_version")
	ctx, cancel := context.WithTimeout(ctx, versionTimeout)
	defer cancel()
	latest, err := c.latest(ctx)
	if err == nil && (latest == nil || latest.IsZero()) {
		err = errors.New("the lookup gave no version")
	}
	if err == nil {
		store.SetWAVersion(*latest)
		c.log.Info("whatsapp.web_version", "version", latest.String(), "source", "lookup")
		if err := os.WriteFile(path, []byte(latest.String()+"\n"), 0o600); err != nil {
			c.log.Warn("whatsapp.web_version_not_saved", jsonlog.Err(err))
		}
		return
	}
	source := "library"
	if saved, readErr := os.ReadFile(path); readErr == nil {
		if v, parseErr := store.ParseVersion(strings.TrimSpace(string(saved))); parseErr == nil && !v.LessThan(store.GetWAVersion()) {
			store.SetWAVersion(v)
			source = "saved"
		}
	} else if !errors.Is(readErr, fs.ErrNotExist) {
		c.log.Warn("whatsapp.web_version_unreadable", jsonlog.Err(readErr))
	}
	c.log.Warn("whatsapp.web_version_lookup_failed", "version", store.GetWAVersion().String(), "source", source, jsonlog.Err(err))
}
