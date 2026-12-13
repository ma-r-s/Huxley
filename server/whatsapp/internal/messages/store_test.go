package messages

import (
	"bytes"
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

const (
	ana = "+573001234567"
	bob = "+570000000002"
)

func open(t *testing.T) (*Store, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "messages.db")
	s, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s, path
}

func add(t *testing.T, s *Store, m Message, voice []byte) bool {
	t.Helper()
	if m.Kind == "" {
		m.Kind = Text
	}
	fresh, err := s.Add(context.Background(), m, voice)
	if err != nil {
		t.Fatal(err)
	}
	return fresh
}

func ids(t *testing.T, s *Store, phone string, since time.Time, limit int) []string {
	t.Helper()
	list, err := s.List(context.Background(), phone, since, limit)
	if err != nil {
		t.Fatal(err)
	}
	out := []string{}
	for _, m := range list {
		out = append(out, m.ID)
	}
	return out
}

func equal(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func TestListIsNewestFirstByPersonTimeAndLimit(t *testing.T) {
	s, _ := open(t)
	now := time.Now().Truncate(time.Second)
	add(t, s, Message{ID: "old", Phone: ana, SentAt: now.Add(-48 * time.Hour)}, nil)
	add(t, s, Message{ID: "a1", Phone: ana, SentAt: now.Add(-2 * time.Minute)}, nil)
	add(t, s, Message{ID: "b1", Phone: bob, SentAt: now.Add(-time.Minute)}, nil)
	add(t, s, Message{ID: "a2", Phone: ana, SentAt: now, FromMe: true}, nil)

	day := now.Add(-24 * time.Hour)
	if got := ids(t, s, "", day, 50); !equal(got, []string{"a2", "b1", "a1"}) {
		t.Errorf("everyone: %v", got)
	}
	if got := ids(t, s, ana, day, 50); !equal(got, []string{"a2", "a1"}) {
		t.Errorf("one person: %v", got)
	}
	if got := ids(t, s, "", day, 1); !equal(got, []string{"a2"}) {
		t.Errorf("limit 1: %v", got)
	}
}

func TestADuplicateIsStoredOnceAndKeepsTheFirst(t *testing.T) {
	s, _ := open(t)
	now := time.Now()
	if !add(t, s, Message{ID: "x", Phone: ana, Text: "first", SentAt: now}, nil) {
		t.Fatal("the first copy was not new")
	}
	if add(t, s, Message{ID: "x", Phone: bob, Text: "second", SentAt: now}, nil) {
		t.Error("the second copy counted as new")
	}
	list, _ := s.List(context.Background(), "", now.Add(-time.Hour), 10)
	if len(list) != 1 || list[0].Text != "first" || list[0].Phone != ana {
		t.Errorf("got %+v", list)
	}
}

func TestOnlyTheAuthorEditsOrDeletes(t *testing.T) {
	s, _ := open(t)
	ctx, now := context.Background(), time.Now()
	add(t, s, Message{ID: "x", Phone: ana, Text: "hola", SentAt: now}, nil)
	if done, _ := s.Edit(ctx, "x", bob, false, "hacked"); done {
		t.Error("another person edited it")
	}
	if done, _ := s.Delete(ctx, "x", ana, true); done {
		t.Error("it was deleted as if it were ours")
	}
	if done, _ := s.Edit(ctx, "x", ana, false, "hola!"); !done {
		t.Error("its author could not edit it")
	}
	list, _ := s.List(ctx, "", now.Add(-time.Hour), 10)
	if list[0].Text != "hola!" {
		t.Errorf("text %q", list[0].Text)
	}
	if done, _ := s.Delete(ctx, "x", ana, false); !done {
		t.Error("its author could not delete it")
	}
}

func TestReadMarks(t *testing.T) {
	s, _ := open(t)
	ctx, now := context.Background(), time.Now()
	add(t, s, Message{ID: "in1", Phone: ana, SentAt: now.Add(-3 * time.Minute)}, nil)
	add(t, s, Message{ID: "in2", Phone: ana, SentAt: now.Add(-2 * time.Minute)}, nil)
	add(t, s, Message{ID: "in3", Phone: ana, SentAt: now}, nil)
	add(t, s, Message{ID: "out", Phone: ana, SentAt: now, FromMe: true}, nil)

	if _, err := s.MarkRead(ctx, "out", ana, true); err != nil {
		t.Fatal(err)
	}
	if _, err := s.MarkChatRead(ctx, ana, now.Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	list, _ := s.List(ctx, "", now.Add(-time.Hour), 10)
	for _, m := range list {
		if want := m.ID != "in3"; m.Read != want {
			t.Errorf("%s read = %v", m.ID, m.Read)
		}
	}
}

func TestVoice(t *testing.T) {
	s, _ := open(t)
	ctx, now, six := context.Background(), time.Now(), 6
	add(t, s, Message{ID: "v", Phone: ana, Kind: Voice, Seconds: &six, SentAt: now}, []byte("proto"))
	add(t, s, Message{ID: "t", Phone: ana, SentAt: now}, nil)
	if got, err := s.Voice(ctx, "v"); err != nil || string(got) != "proto" {
		t.Errorf("got %q, %v", got, err)
	}
	for _, id := range []string{"t", "nope"} {
		if _, err := s.Voice(ctx, id); !errors.Is(err, ErrNotFound) {
			t.Errorf("%s: %v", id, err)
		}
	}
}

func TestRetentionDeletesTheTextItself(t *testing.T) {
	s, path := open(t)
	ctx, now := context.Background(), time.Now()
	secret := "palabra-muy-vieja"
	add(t, s, Message{ID: "old", Phone: ana, Text: secret, SentAt: now.Add(-Keep - time.Hour)}, nil)
	add(t, s, Message{ID: "new", Phone: ana, Text: "hoy", SentAt: now.Add(-Keep + time.Hour)}, nil)
	n, err := s.Prune(ctx, now.Add(-Keep))
	if err != nil || n != 1 {
		t.Fatalf("pruned %d, %v", n, err)
	}
	if got := ids(t, s, "", time.Time{}, 10); !equal(got, []string{"new"}) {
		t.Errorf("left %v", got)
	}
	for _, file := range []string{path, path + "-wal"} {
		if data, err := os.ReadFile(file); err == nil && bytes.Contains(data, []byte(secret)) {
			t.Errorf("%s still holds the text", filepath.Base(file))
		}
	}
}
