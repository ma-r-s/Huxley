// Package messages keeps the last two weeks of one person's 1:1 messages.
package messages

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"time"

	_ "modernc.org/sqlite" // the "sqlite" driver, no cgo
)

// Keep is how long a message stays.
const Keep = 14 * 24 * time.Hour

// Message is one 1:1 message, in the shape the API serves. Phone and Name are
// always the other person's, FromMe says who wrote it.
type Message struct {
	ID      string    `json:"id"`
	Phone   string    `json:"phone"`
	Name    string    `json:"name"`
	Kind    string    `json:"kind"`
	Text    string    `json:"text"`
	Seconds *int      `json:"seconds"`
	SentAt  time.Time `json:"sent_at"`
	FromMe  bool      `json:"from_me"`
	// Read: an incoming message was opened on the person's phone, or an outgoing
	// one was read by the other person.
	Read bool `json:"read"`
}

// Kinds of message.
const (
	Text     = "text"
	Voice    = "voice"
	Image    = "image"
	Video    = "video"
	Document = "document"
	Sticker  = "sticker"
	Other    = "other"
)

// ErrNotFound means there is no such message, or it holds no voice note.
var ErrNotFound = errors.New("message not found")

// Store is messages.db.
type Store struct{ db *sql.DB }

const schema = `
CREATE TABLE IF NOT EXISTS messages (
	id      TEXT PRIMARY KEY,
	phone   TEXT NOT NULL,
	name    TEXT NOT NULL,
	kind    TEXT NOT NULL,
	text    TEXT NOT NULL,
	seconds INTEGER,
	sent_at INTEGER NOT NULL,
	from_me INTEGER NOT NULL,
	read    INTEGER NOT NULL,
	voice   BLOB
);
CREATE INDEX IF NOT EXISTS messages_by_time ON messages (sent_at);
CREATE INDEX IF NOT EXISTS messages_by_phone ON messages (phone, sent_at);
`

// Open opens or creates the store at path.
func Open(path string) (*Store, error) {
	// secure_delete: what retention deletes is overwritten, not just unlinked.
	db, err := sql.Open("sqlite", "file:"+(&url.URL{Path: path}).EscapedPath()+
		"?_pragma=busy_timeout(5000)&_pragma=journal_mode(WAL)&_pragma=secure_delete(1)")
	if err != nil {
		return nil, fmt.Errorf("open messages: %w", err)
	}
	db.SetMaxOpenConns(1)
	if _, err := db.Exec(schema); err != nil {
		return nil, errors.Join(fmt.Errorf("create messages schema: %w", err), db.Close())
	}
	return &Store{db: db}, nil
}

// Close closes the database.
func (s *Store) Close() error { return s.db.Close() }

// Add stores a message once. voice is what Voice gives back later, nil for
// anything but a voice note. It reports false when the id was already there:
// WhatsApp delivers some messages twice.
func (s *Store) Add(ctx context.Context, m Message, voice []byte) (bool, error) {
	res, err := s.db.ExecContext(ctx,
		`INSERT INTO messages (id, phone, name, kind, text, seconds, sent_at, from_me, read, voice)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING`,
		m.ID, m.Phone, m.Name, m.Kind, m.Text, m.Seconds, m.SentAt.Unix(), m.FromMe, m.Read, voice)
	if err != nil {
		return false, fmt.Errorf("add message: %w", err)
	}
	n, err := res.RowsAffected()
	return n > 0, err
}

// Edit replaces the text of a message. Only its own author's copy matches.
func (s *Store) Edit(ctx context.Context, id, phone string, fromMe bool, text string) (bool, error) {
	return s.changed(ctx, `UPDATE messages SET text = ? WHERE id = ? AND phone = ? AND from_me = ?`,
		text, id, phone, fromMe)
}

// Delete removes a message its author deleted for everyone.
func (s *Store) Delete(ctx context.Context, id, phone string, fromMe bool) (bool, error) {
	return s.changed(ctx, `DELETE FROM messages WHERE id = ? AND phone = ? AND from_me = ?`, id, phone, fromMe)
}

// MarkRead marks one message read. fromMe says whose it was.
func (s *Store) MarkRead(ctx context.Context, id, phone string, fromMe bool) (bool, error) {
	return s.changed(ctx, `UPDATE messages SET read = 1 WHERE id = ? AND phone = ? AND from_me = ? AND read = 0`,
		id, phone, fromMe)
}

// MarkChatRead marks everything a person sent up to a moment as read.
func (s *Store) MarkChatRead(ctx context.Context, phone string, until time.Time) (bool, error) {
	return s.changed(ctx, `UPDATE messages SET read = 1 WHERE phone = ? AND from_me = 0 AND read = 0 AND sent_at <= ?`,
		phone, until.Unix())
}

func (s *Store) changed(ctx context.Context, query string, args ...any) (bool, error) {
	res, err := s.db.ExecContext(ctx, query, args...)
	if err != nil {
		return false, fmt.Errorf("update messages: %w", err)
	}
	n, err := res.RowsAffected()
	return n > 0, err
}

// List returns the messages since a moment, newest first. An empty phone means
// everyone.
func (s *Store) List(ctx context.Context, phone string, since time.Time, limit int) ([]Message, error) {
	rows, err := s.db.QueryContext(ctx,
		`SELECT id, phone, name, kind, text, seconds, sent_at, from_me, read FROM messages
		 WHERE (? = '' OR phone = ?) AND sent_at >= ? ORDER BY sent_at DESC, rowid DESC LIMIT ?`,
		phone, phone, since.Unix(), limit)
	if err != nil {
		return nil, fmt.Errorf("list messages: %w", err)
	}
	defer rows.Close()
	out := []Message{}
	for rows.Next() {
		var m Message
		var sentAt int64
		if err := rows.Scan(&m.ID, &m.Phone, &m.Name, &m.Kind, &m.Text, &m.Seconds, &sentAt, &m.FromMe, &m.Read); err != nil {
			return nil, fmt.Errorf("read message: %w", err)
		}
		m.SentAt = time.Unix(sentAt, 0).UTC()
		out = append(out, m)
	}
	return out, rows.Err()
}

// Voice returns what Add was given for a voice note.
func (s *Store) Voice(ctx context.Context, id string) ([]byte, error) {
	var voice []byte
	err := s.db.QueryRowContext(ctx, `SELECT voice FROM messages WHERE id = ?`, id).Scan(&voice)
	if errors.Is(err, sql.ErrNoRows) || (err == nil && len(voice) == 0) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("find voice note: %w", err)
	}
	return voice, nil
}

// Prune deletes what was sent before a moment, from the write-ahead log too.
func (s *Store) Prune(ctx context.Context, before time.Time) (int64, error) {
	res, err := s.db.ExecContext(ctx, `DELETE FROM messages WHERE sent_at < ?`, before.Unix())
	if err != nil {
		return 0, fmt.Errorf("prune messages: %w", err)
	}
	n, err := res.RowsAffected()
	if err == nil && n > 0 {
		_, err = s.db.ExecContext(ctx, `PRAGMA wal_checkpoint(TRUNCATE)`)
	}
	return n, err
}
