// Command huxley-whatsapp links one person's WhatsApp account to Huxley: it
// keeps the connection and serves the account's 1:1 messages on localhost.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime/debug"
	"syscall"
	"time"

	"huxley/whatsapp/internal/api"
	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
	"huxley/whatsapp/internal/wa"
)

// version is the commit, set with -ldflags "-X main.version=...".
var version = ""

const usage = "usage: huxley-whatsapp serve --dir DIR [--listen 127.0.0.1:8775]"

func main() {
	if len(os.Args) < 2 || os.Args[1] != "serve" {
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	flags := flag.NewFlagSet("serve", flag.ExitOnError)
	dir := flags.String("dir", "", "where the session, the messages and the token live")
	listen := flags.String("listen", "127.0.0.1:8775", "loopback address to serve on")
	_ = flags.Parse(os.Args[2:])
	if *dir == "" || flags.NArg() > 0 {
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
	log := jsonlog.New(os.Stderr, slog.LevelInfo)
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := serve(ctx, log, *dir, *listen); err != nil {
		log.Error("whatsapp.failed", "error", err.Error())
		os.Exit(1)
	}
}

func serve(ctx context.Context, log *slog.Logger, dir, listen string) (err error) {
	ln, err := api.Listen(listen)
	if err != nil {
		return err
	}
	defer ln.Close()

	// Everything this process writes is the owner's alone, SQLite's side files too.
	syscall.Umask(0o077)
	if dir, err = filepath.Abs(dir); err != nil {
		return err
	}
	unlock, err := lock(dir)
	if err != nil {
		return err
	}
	defer unlock()
	token, err := api.Token(filepath.Join(dir, "token"))
	if err != nil {
		return fmt.Errorf("token: %w", err)
	}
	store, err := messages.Open(filepath.Join(dir, "messages.db"))
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, store.Close()) }()

	hub := api.NewHub(log)
	client, err := wa.Open(ctx, log, dir, store, hub.Publish)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, client.Close()) }()

	go prune(ctx, log, store)
	online := make(chan struct{})
	go func() {
		defer close(online)
		client.Run(ctx)
	}()

	server := &http.Server{
		Handler:           api.New(log, client, hub, token, commit()),
		ReadHeaderTimeout: 5 * time.Second,
	}
	failed := make(chan error, 1)
	go func() { failed <- server.Serve(ln) }()
	log.Info("whatsapp.serving", "listen", ln.Addr().String(), "version", commit(), "paired", client.Status().Paired)

	select {
	case err = <-failed:
		return err
	case <-ctx.Done():
	}
	log.Info("whatsapp.stopping")
	<-online
	// The event sockets never end by themselves: give requests a moment, then go.
	grace, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_ = server.Shutdown(grace)
	return server.Close()
}

// lock makes sure one process uses the directory: two clients on one session
// throw each other off WhatsApp forever.
func lock(dir string) (unlock func(), err error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	if err := os.Chmod(dir, 0o700); err != nil {
		return nil, err
	}
	f, err := os.OpenFile(filepath.Join(dir, "lock"), os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return nil, errors.Join(fmt.Errorf("%s is in use by another huxley-whatsapp: %w", dir, err), f.Close())
	}
	return func() { _ = f.Close() }, nil
}

// prune keeps two weeks of messages.
func prune(ctx context.Context, log *slog.Logger, store *messages.Store) {
	hourly := time.NewTicker(time.Hour)
	defer hourly.Stop()
	for {
		n, err := store.Prune(ctx, time.Now().Add(-messages.Keep))
		if err != nil && ctx.Err() == nil {
			log.Error("whatsapp.prune_failed", jsonlog.Err(err))
		} else if n > 0 {
			log.Info("whatsapp.pruned", "messages", n)
		}
		select {
		case <-ctx.Done():
			return
		case <-hourly.C:
		}
	}
}

func commit() string {
	if version != "" {
		return version
	}
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, setting := range info.Settings {
			if setting.Key == "vcs.revision" && len(setting.Value) >= 8 {
				return setting.Value[:8]
			}
		}
	}
	return "dev"
}
