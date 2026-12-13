package wa

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	whatsmeow "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/proto/waAdv"
	"github.com/polymorfa/hypermeow/proto/waCommon"
	"github.com/polymorfa/hypermeow/proto/waE2E"
	"github.com/polymorfa/hypermeow/proto/waHistorySync"
	"github.com/polymorfa/hypermeow/proto/waSyncAction"
	"github.com/polymorfa/hypermeow/proto/waWeb"
	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
	"github.com/polymorfa/hypermeow/types/events"
	"google.golang.org/protobuf/proto"

	"huxley/whatsapp/internal/api"
	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

var (
	me     = types.NewJID("570000000001", types.DefaultUserServer)
	ana    = types.NewJID("573001234567", types.DefaultUserServer)
	anaLID = types.NewJID("111111111111111", types.HiddenUserServer)
	leoLID = types.NewJID("222222222222222", types.HiddenUserServer)
)

const anaPhone = "+573001234567"

type rig struct {
	*Client
	t      *testing.T
	logs   *bytes.Buffer
	events []any
}

// newRig is a linked account on real stores, with no network: nothing here
// calls Connect.
func newRig(t *testing.T) *rig {
	t.Helper()
	ctx, dir := context.Background(), t.TempDir()
	r := &rig{t: t, logs: &bytes.Buffer{}}
	log := jsonlog.New(r.logs, slog.LevelInfo)
	msgs, err := messages.Open(filepath.Join(dir, "messages.db"))
	if err != nil {
		t.Fatal(err)
	}
	session, err := sqlstore.New(ctx, "sqlite",
		"file:"+filepath.Join(dir, "session.db")+"?_pragma=foreign_keys(1)&_pragma=busy_timeout(10000)", nil)
	if err != nil {
		t.Fatal(err)
	}
	device := session.NewDevice()
	own := types.NewADJID(me.User, 0, 7)
	device.ID, device.LID, device.PushName = &own, types.NewJID("999999999999999", types.HiddenUserServer), "Abuelo"
	device.Account = &waAdv.ADVSignedDeviceIdentity{
		Details: []byte{1}, AccountSignature: make([]byte, 64), AccountSignatureKey: make([]byte, 32), DeviceSignature: make([]byte, 64),
	}
	if err := device.Save(ctx); err != nil {
		t.Fatal(err)
	}
	if err := session.Close(); err != nil {
		t.Fatal(err)
	}
	// Opened the way serve does, from the file.
	r.Client, err = Open(ctx, log, dir, msgs, func(ev any) { r.events = append(r.events, ev) })
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = r.Client.Close(); _ = msgs.Close() })
	return r
}

func incoming(id string, chat types.JID, m *waE2E.Message) *events.Message {
	return (&events.Message{
		Info: types.MessageInfo{
			MessageSource: types.MessageSource{Chat: chat, Sender: chat},
			ID:            id, PushName: "Anita", Timestamp: time.Now().Truncate(time.Second),
		},
		RawMessage: m,
	}).UnwrapRaw()
}

func text(s string) *waE2E.Message { return &waE2E.Message{Conversation: proto.String(s)} }

func (r *rig) list() []messages.Message {
	r.t.Helper()
	list, err := r.Messages(context.Background(), "", time.Now().Add(-messages.Keep), 100)
	if err != nil {
		r.t.Fatal(err)
	}
	return list
}

func (r *rig) noLeak(words ...string) {
	r.t.Helper()
	for _, word := range append(words, "3001234567", anaLID.User, leoLID.User, "Ana", "Abuelo") {
		if strings.Contains(r.logs.String(), word) {
			r.t.Errorf("the log holds %q:\n%s", word, r.logs)
		}
	}
}

func TestOpenReadsTheLinkedAccount(t *testing.T) {
	r := newRig(t)
	st := r.Status()
	if !st.Paired || st.Connected || st.Me == nil || *st.Me != (api.Me{Phone: "+570000000001", Name: "Abuelo"}) {
		t.Errorf("status %+v %+v", st, st.Me)
	}
	info, err := os.Stat(filepath.Join(r.dir, "session.db"))
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Errorf("session.db: %v, %v", info.Mode(), err)
	}
}

func TestWithoutALinkedDeviceItStaysUpUnpaired(t *testing.T) {
	dir := t.TempDir()
	msgs, err := messages.Open(filepath.Join(dir, "messages.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer msgs.Close()
	out := &bytes.Buffer{}
	c, err := Open(context.Background(), jsonlog.New(out, slog.LevelInfo), dir, msgs, func(any) {})
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	c.latest = func(context.Context) (*store.WAVersionContainer, error) {
		t.Error("an unpaired client went looking for WhatsApp")
		return nil, errors.New("no")
	}
	c.Run(context.Background()) // returns instead of connecting
	if st := c.Status(); st.Paired || st.Connected || st.Me != nil {
		t.Errorf("status %+v", st)
	}
	if _, err := c.Messages(context.Background(), "", time.Now(), 10); err != nil {
		t.Errorf("listing: %v", err)
	}
	if _, err := c.Send(context.Background(), anaPhone, "hola"); !errors.Is(err, api.ErrNotConnected) {
		t.Errorf("sending: %v", err)
	}
	if !strings.Contains(out.String(), "whatsapp.not_paired") {
		t.Errorf("log %s", out)
	}
}

func TestAMessageIsStoredAnnouncedAndLoggedWithoutItsContent(t *testing.T) {
	r := newRig(t)
	r.handle(incoming("m1", ana, text("llegué bien")))
	list := r.list()
	if len(list) != 1 {
		t.Fatalf("stored %+v", list)
	}
	m := list[0]
	if m.ID != "m1" || m.Phone != anaPhone || m.Name != "Anita" || m.Kind != "text" || m.Text != "llegué bien" || m.FromMe || m.Read {
		t.Errorf("stored %+v", m)
	}
	if len(r.events) != 1 {
		t.Fatalf("announced %v", r.events)
	}
	r.handle(incoming("m1", ana, text("llegué bien")))
	if len(r.events) != 1 || len(r.list()) != 1 {
		t.Error("a second delivery of the same message was news")
	}
	r.noLeak("llegué", "Anita")
	if !strings.Contains(r.logs.String(), `"phone_tail":"67"`) {
		t.Errorf("log %s", r.logs)
	}
}

func TestMessagesFromWhileItWasOffAreTreatedLikeAnyOther(t *testing.T) {
	r := newRig(t)
	late := incoming("late", ana, text("ayer"))
	late.Info.Timestamp = time.Now().Add(-26 * time.Hour)
	ancient := incoming("ancient", ana, text("hace un mes"))
	ancient.Info.Timestamp = time.Now().Add(-messages.Keep - time.Hour)
	r.handle(late)
	r.handle(ancient)
	if list := r.list(); len(list) != 1 || list[0].ID != "late" || len(r.events) != 1 {
		t.Errorf("stored %+v, announced %d", list, len(r.events))
	}
}

func TestGroupsStatusAndTheRestLeaveNoTrace(t *testing.T) {
	r := newRig(t)
	for name, chat := range map[string]types.JID{
		"group":      types.NewJID("120363000000000000", types.GroupServer),
		"status":     types.StatusBroadcastJID,
		"broadcast":  types.NewJID("1700000000", types.BroadcastServer),
		"newsletter": types.NewJID("120363000000000001", types.NewsletterServer),
		"bot":        types.NewJID("867051314767696", types.BotServer),
		"meta ai":    types.NewJID("13135550002", types.DefaultUserServer),
		"whatsapp":   types.NewJID("0", types.DefaultUserServer),
	} {
		evt := incoming("x-"+name, chat, text("ruido"))
		evt.Info.Sender = ana
		evt.Info.IsGroup = chat.Server == types.GroupServer || chat.Server == types.BroadcastServer
		r.handle(evt)
		r.handle(&events.UndecryptableMessage{Info: evt.Info})
		r.handle(&events.Receipt{MessageSource: evt.Info.MessageSource, MessageIDs: []string{"x-" + name}, Type: types.ReceiptTypeRead})
		if n := len(r.list()); n != 0 {
			t.Errorf("%s: stored %d", name, n)
		}
		if len(r.events) != 0 {
			t.Errorf("%s: announced", name)
		}
		if r.logs.Len() != 0 {
			t.Errorf("%s: logged %s", name, r.logs)
		}
		r.events = nil
		r.logs.Reset()
	}
}

func TestLIDsBecomePhones(t *testing.T) {
	r := newRig(t)
	ctx := context.Background()

	withAlt := incoming("alt", anaLID, text("a"))
	withAlt.Info.SenderAlt = types.NewADJID(ana.User, 0, 3)
	r.handle(withAlt)

	toAna := incoming("out", anaLID, text("b"))
	toAna.Info.IsFromMe, toAna.Info.Sender, toAna.Info.RecipientAlt = true, me, ana
	r.handle(toAna)

	r.handle(incoming("unknown", leoLID, text("c")))
	if err := r.wa.Store.LIDs.PutLIDMapping(ctx, leoLID, types.NewJID("570000000002", types.DefaultUserServer)); err != nil {
		t.Fatal(err)
	}
	r.handle(incoming("known", leoLID, text("d")))

	got := map[string]string{}
	for _, m := range r.list() {
		got[m.ID] = m.Phone
		if m.FromMe != (m.ID == "out") {
			t.Errorf("%s from me: %v", m.ID, m.FromMe)
		}
	}
	want := map[string]string{"alt": anaPhone, "out": anaPhone, "known": "+570000000002"}
	if len(got) != len(want) {
		t.Errorf("stored %v", got)
	}
	for id, phone := range want {
		if got[id] != phone {
			t.Errorf("%s is from %q", id, got[id])
		}
	}
	if !strings.Contains(r.logs.String(), "whatsapp.message_unresolved") {
		t.Error("a sender without a phone was dropped without a word")
	}
	r.noLeak()
}

func TestTheAddressBookNameWins(t *testing.T) {
	r := newRig(t)
	ctx := context.Background()
	r.handle(incoming("m1", ana, text("hola")))
	if err := r.wa.Store.LIDs.PutLIDMapping(ctx, anaLID, ana); err != nil {
		t.Fatal(err)
	}
	if err := r.wa.Store.Contacts.PutContactName(ctx, anaLID, "Ana", "Ana María"); err != nil {
		t.Fatal(err)
	}
	if name := r.list()[0].Name; name != "Ana María" {
		t.Errorf("name %q", name)
	}
}

func TestKinds(t *testing.T) {
	album := &waE2E.MessageContextInfo{MessageAssociation: &waE2E.MessageAssociation{
		AssociationType: waE2E.MessageAssociation_MEDIA_ALBUM.Enum()}}
	hd := &waE2E.MessageContextInfo{MessageAssociation: &waE2E.MessageAssociation{
		AssociationType: waE2E.MessageAssociation_HD_IMAGE_DUAL_UPLOAD.Enum()}}
	photo := &waE2E.Message{ImageMessage: &waE2E.ImageMessage{Caption: proto.String("el perro")}}
	for name, c := range map[string]struct {
		m       *waE2E.Message
		kind    string
		text    string
		seconds int
	}{
		"plain":       {text("hola"), "text", "hola", 0},
		"link":        {&waE2E.Message{ExtendedTextMessage: &waE2E.ExtendedTextMessage{Text: proto.String("mira")}}, "text", "mira", 0},
		"voice":       {&waE2E.Message{AudioMessage: &waE2E.AudioMessage{PTT: proto.Bool(true), Seconds: proto.Uint32(6)}}, "voice", "", 6},
		"song":        {&waE2E.Message{AudioMessage: &waE2E.AudioMessage{Seconds: proto.Uint32(180)}}, "other", "", 180},
		"photo":       {photo, "image", "el perro", 0},
		"video":       {&waE2E.Message{VideoMessage: &waE2E.VideoMessage{Seconds: proto.Uint32(9)}}, "video", "", 9},
		"video note":  {&waE2E.Message{PtvMessage: &waE2E.VideoMessage{Seconds: proto.Uint32(4)}}, "video", "", 4},
		"document":    {&waE2E.Message{DocumentMessage: &waE2E.DocumentMessage{FileName: proto.String("factura.pdf")}}, "document", "factura.pdf", 0},
		"sticker":     {&waE2E.Message{StickerMessage: &waE2E.StickerMessage{}}, "sticker", "", 0},
		"location":    {&waE2E.Message{LocationMessage: &waE2E.LocationMessage{}}, "other", "", 0},
		"disappears":  {&waE2E.Message{EphemeralMessage: &waE2E.FutureProofMessage{Message: text("shh")}}, "text", "shh", 0},
		"company":     {&waE2E.Message{ButtonsMessage: &waE2E.ButtonsMessage{ContentText: proto.String("su cita es mañana")}}, "text", "su cita es mañana", 0},
		"album photo": {&waE2E.Message{AssociatedChildMessage: &waE2E.FutureProofMessage{Message: photo}, MessageContextInfo: album}, "image", "el perro", 0},

		"hd copy":   {&waE2E.Message{AssociatedChildMessage: &waE2E.FutureProofMessage{Message: photo}, MessageContextInfo: hd}, "", "", 0},
		"reaction":  {&waE2E.Message{ReactionMessage: &waE2E.ReactionMessage{Text: proto.String("x")}}, "", "", 0},
		"album":     {&waE2E.Message{AlbumMessage: &waE2E.AlbumMessage{}}, "", "", 0},
		"group key": {&waE2E.Message{SenderKeyDistributionMessage: &waE2E.SenderKeyDistributionMessage{}}, "", "", 0},
		"empty":     {&waE2E.Message{MessageContextInfo: &waE2E.MessageContextInfo{}}, "", "", 0},
		"nil":       {nil, "", "", 0},
	} {
		got, ok := classify(incoming("k", ana, c.m).Message)
		if ok != (c.kind != "") || (ok && (got.kind != c.kind || got.text != c.text)) {
			t.Errorf("%s: %+v, %v", name, got, ok)
		}
		if (got.seconds == nil) != (c.seconds == 0) || (got.seconds != nil && *got.seconds != c.seconds) {
			t.Errorf("%s: seconds %v", name, got.seconds)
		}
		if (got.voice != nil) != (c.kind == "voice") {
			t.Errorf("%s: can be downloaded: %v", name, got.voice != nil)
		}
	}
}

func TestEditsAndDeletions(t *testing.T) {
	r := newRig(t)
	r.handle(incoming("m1", ana, text("a las 3")))
	key := &waCommon.MessageKey{ID: proto.String("m1")}
	r.handle(incoming("e1", ana, &waE2E.Message{EditedMessage: &waE2E.FutureProofMessage{Message: &waE2E.Message{
		ProtocolMessage: &waE2E.ProtocolMessage{
			Type: waE2E.ProtocolMessage_MESSAGE_EDIT.Enum(), Key: key, EditedMessage: text("a las 4"),
		}}}}))
	if list := r.list(); len(list) != 1 || list[0].Text != "a las 4" {
		t.Errorf("after the edit: %+v", list)
	}
	revoke := &waE2E.Message{ProtocolMessage: &waE2E.ProtocolMessage{Type: waE2E.ProtocolMessage_REVOKE.Enum(), Key: key}}
	r.handle(incoming("r0", types.NewJID("570000000002", types.DefaultUserServer), revoke))
	if len(r.list()) != 1 {
		t.Error("someone else deleted it")
	}
	r.handle(incoming("r1", ana, revoke))
	if list := r.list(); len(list) != 0 {
		t.Errorf("after the deletion: %+v", list)
	}
	if len(r.events) != 1 {
		t.Errorf("%d events for one message", len(r.events))
	}
}

func TestReadOnThePhoneAndReadByTheOther(t *testing.T) {
	r := newRig(t)
	r.handle(incoming("in", ana, text("hola")))
	out := incoming("out", ana, text("quiubo"))
	out.Info.IsFromMe, out.Info.Sender = true, me
	r.handle(out)
	read := func(id string) bool {
		for _, m := range r.list() {
			if m.ID == id {
				return m.Read
			}
		}
		t.Fatalf("no %s", id)
		return false
	}
	byAna := types.MessageSource{Chat: anaLID, Sender: anaLID, SenderAlt: ana}
	r.handle(&events.Receipt{MessageSource: byAna, MessageIDs: []string{"out", "in"}, Type: types.ReceiptTypeDelivered})
	if read("out") {
		t.Error("delivered counted as read")
	}
	r.handle(&events.Receipt{MessageSource: byAna, MessageIDs: []string{"out", "in"}, Type: types.ReceiptTypeRead})
	if !read("out") || read("in") {
		t.Errorf("Ana read ours: out %v, in %v", read("out"), read("in"))
	}
	r.handle(&events.Receipt{MessageSource: types.MessageSource{Chat: ana, Sender: me, IsFromMe: true},
		MessageIDs: []string{"in"}, Type: types.ReceiptTypeReadSelf})
	if !read("in") {
		t.Error("reading on the phone did not count")
	}
	r.handle(incoming("in2", ana, text("otra")))
	r.handle(&events.MarkChatAsRead{JID: ana, Timestamp: time.Now().Add(time.Second),
		Action: &waSyncAction.MarkChatAsReadAction{Read: proto.Bool(true)}})
	if !read("in2") {
		t.Error("marking the chat as read did not count")
	}
}

func TestHistoryIsKeptFilteredAndNotAnnounced(t *testing.T) {
	r := newRig(t)
	now := time.Now()
	item := func(id string, ago time.Duration, fromMe bool, m *waE2E.Message) *waHistorySync.HistorySyncMsg {
		status := waWeb.WebMessageInfo_READ
		return &waHistorySync.HistorySyncMsg{Message: &waWeb.WebMessageInfo{
			Key:              &waCommon.MessageKey{ID: proto.String(id), FromMe: proto.Bool(fromMe), RemoteJID: proto.String(anaLID.String())},
			MessageTimestamp: proto.Uint64(uint64(now.Add(-ago).Unix())), Message: m, Status: &status,
		}}
	}
	group := "120363000000000000@g.us"
	r.handle(&events.HistorySync{Data: &waHistorySync.HistorySync{
		SyncType: waHistorySync.HistorySync_INITIAL_BOOTSTRAP.Enum(),
		PhoneNumberToLidMappings: []*waHistorySync.PhoneNumberToLIDMapping{
			{PnJID: proto.String(ana.String()), LidJID: proto.String(anaLID.String())},
		},
		Conversations: []*waHistorySync.Conversation{
			{ID: proto.String(anaLID.String()), UnreadCount: proto.Uint32(1), Messages: []*waHistorySync.HistorySyncMsg{
				item("h2", time.Minute, false, text("nuevo")),
				item("h1", time.Hour, false, text("visto")),
				item("h3", 2*time.Hour, true, text("mío")),
				item("h0", messages.Keep+time.Hour, false, text("viejo")),
			}},
			{ID: &group, Messages: []*waHistorySync.HistorySyncMsg{item("g1", time.Minute, false, text("grupo"))}},
		},
	}})
	got := map[string]bool{}
	for _, m := range r.list() {
		got[m.ID] = m.Read
		if m.Phone != anaPhone {
			t.Errorf("%s is from %q", m.ID, m.Phone)
		}
	}
	if len(got) != 3 || got["h2"] || !got["h1"] || !got["h3"] {
		t.Errorf("kept (id: read) %v", got)
	}
	if len(r.events) != 0 {
		t.Errorf("announced %v", r.events)
	}
	r.noLeak("nuevo", "grupo")
}

func TestTheLibrarysWarningsCarryNoArguments(t *testing.T) {
	out := &bytes.Buffer{}
	lib := libLog{jsonlog.New(out, slog.LevelInfo), "client"}.Sub("Recv")
	lib.Infof("from %s", ana)
	lib.Warnf("Failed to handle %s from %s: %v", "llegué bien", ana, errors.New("no session with 573001234567:3"))
	got := out.String()
	for _, want := range []string{`"event":"whatsapp.lib"`, `"module":"client/Recv"`, "Failed to handle %s from %s", "no session with *67:3"} {
		if !strings.Contains(got, want) {
			t.Errorf("no %q in %s", want, got)
		}
	}
	for _, leak := range []string{"llegué", "3001234567"} {
		if strings.Contains(got, leak) {
			t.Errorf("leaks %q: %s", leak, got)
		}
	}
	if strings.Count(got, "\n") != 1 {
		t.Errorf("info lines pass: %s", got)
	}
}

func TestErrorsKeepTheirMeaning(t *testing.T) {
	for _, c := range []struct{ in, want error }{
		{whatsmeow.ErrNotConnected, api.ErrNotConnected},
		{whatsmeow.ErrIQDisconnected, api.ErrNotConnected},
		{whatsmeow.ErrMessageTimedOut, api.ErrTimeout},
		{whatsmeow.ErrIQTimedOut, api.ErrTimeout},
		{context.DeadlineExceeded, api.ErrTimeout},
	} {
		if got := translate(c.in); !errors.Is(got, c.want) {
			t.Errorf("%v became %v", c.in, got)
		}
	}
	if err := translate(nil); err != nil {
		t.Errorf("nil became %v", err)
	}
}
