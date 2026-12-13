package wa

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/types/events"
)

func TestWaitsGrowAndAnOutdatedClientNeverHurries(t *testing.T) {
	var b backoff
	for i, want := range []time.Duration{2, 4, 8, 16, 32, 64, 120, 120} {
		if got := b.next(ending{why: dropped}, 0); got != want*time.Second {
			t.Errorf("drop %d: wait %v", i, got)
		}
	}
	if got := b.next(ending{why: dropped}, 2*steady); got != 2*time.Second {
		t.Errorf("after a steady connection: %v", got)
	}
	total := time.Duration(0)
	for i := range 10 {
		got := b.next(ending{why: outdated}, 0)
		if got < 2*time.Minute || got > time.Hour {
			t.Errorf("outdated %d: wait %v", i, got)
		}
		total += got
	}
	if total < 5*time.Hour {
		t.Errorf("ten tries in %v", total)
	}
	if got := b.next(ending{why: banned, expire: 30 * time.Hour}, 0); got != 30*time.Hour {
		t.Errorf("banned for 30 h: wait %v", got)
	}
	for why := dropped; why < loggedOut; why++ {
		if waits[why][0] == 0 || waits[why][1] < waits[why][0] {
			t.Errorf("%v has no waits", why)
		}
	}
}

func TestEachEndHasItsCause(t *testing.T) {
	r := newRig(t)
	for _, c := range []struct {
		evt  any
		want cause
	}{
		{&events.Disconnected{}, dropped},
		{&events.ManualLoginReconnect{}, dropped},
		{&events.KeepAliveTimeout{ErrorCount: maxPingFailures}, dropped},
		{&events.StreamReplaced{}, replaced},
		{&events.ClientOutdated{}, outdated},
		{&events.TemporaryBan{Expire: time.Hour}, banned},
		{&events.ConnectFailure{Reason: events.ConnectFailureGeneric}, refused},
		{&events.LoggedOut{}, loggedOut},
	} {
		r.handle(c.evt)
		select {
		case got := <-r.down:
			if got.why != c.want {
				t.Errorf("%T: %v", c.evt, got.why)
			}
		default:
			t.Errorf("%T did not end the connection", c.evt)
		}
	}
	r.handle(&events.KeepAliveTimeout{ErrorCount: 1})
	if len(r.down) != 0 {
		t.Error("one lost ping ended the connection")
	}
	if !strings.Contains(r.logs.String(), `"level":"error","event":"whatsapp.client_outdated"`) {
		t.Errorf("no clear line about the version:\n%s", r.logs)
	}
	r.handle(&events.Connected{})
	if r.Status().Connected {
		t.Error("a late Connected event counted with no socket open")
	}
}

func TestTheWebVersionIsLookedUpAndTheLastGoodOneKept(t *testing.T) {
	built := store.GetWAVersion()
	t.Cleanup(func() { store.SetWAVersion(built) })
	r := newRig(t)
	ctx := context.Background()
	found := store.WAVersionContainer{2, 3000, built[2] + 500}

	r.latest = func(context.Context) (*store.WAVersionContainer, error) { return nil, errors.New("offline") }
	r.useLatestVersion(ctx)
	if got := store.GetWAVersion(); got != built {
		t.Errorf("with nothing saved: %v", got)
	}

	r.latest = func(context.Context) (*store.WAVersionContainer, error) { return &found, nil }
	r.useLatestVersion(ctx)
	if got := store.GetWAVersion(); got != found {
		t.Errorf("after the lookup: %v", got)
	}

	store.SetWAVersion(built) // a restart, without network
	r.latest = func(context.Context) (*store.WAVersionContainer, error) { return nil, errors.New("offline") }
	r.useLatestVersion(ctx)
	if got := store.GetWAVersion(); got != found {
		t.Errorf("the saved one was not used: %v", got)
	}
	if !strings.Contains(r.logs.String(), `"event":"whatsapp.web_version_lookup_failed"`) {
		t.Error("the failed lookup was not logged")
	}

	store.SetWAVersion(built)
	if err := os.WriteFile(filepath.Join(r.dir, "web_version"), []byte("rubbish"), 0o600); err != nil {
		t.Fatal(err)
	}
	r.useLatestVersion(ctx)
	if got := store.GetWAVersion(); got != built {
		t.Errorf("with a broken file: %v", got)
	}
}
