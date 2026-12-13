package wa

import (
	"cmp"
	"context"
	"slices"
	"strings"
	"time"

	"github.com/polymorfa/hypermeow/proto/waE2E"
	"github.com/polymorfa/hypermeow/proto/waHistorySync"
	"github.com/polymorfa/hypermeow/proto/waWeb"
	"github.com/polymorfa/hypermeow/types"
	"github.com/polymorfa/hypermeow/types/events"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protoreflect"

	"huxley/whatsapp/internal/api"
	"huxley/whatsapp/internal/jsonlog"
	"huxley/whatsapp/internal/messages"
)

// handle takes every event of the library. Those about messages run on its
// receive loop, so they only touch the local store.
func (c *Client) handle(evt any) {
	ctx := context.Background()
	switch evt := evt.(type) {
	case *events.Message:
		c.onMessage(ctx, evt)
	case *events.HistorySync:
		c.onHistory(ctx, evt.Data)
	case *events.Receipt:
		c.onReceipt(ctx, evt)
	case *events.MarkChatAsRead:
		if phone, ok := c.phoneOf(ctx, evt.JID, types.EmptyJID); ok && oneToOne(evt.JID) && evt.Action.GetRead() {
			c.failedStore(c.store.MarkChatRead(ctx, phone, evt.Timestamp))
		}
	case *events.UndecryptableMessage:
		if oneToOne(evt.Info.Chat) {
			phone, _ := c.phoneOf(ctx, evt.Info.Chat, altOf(evt.Info.MessageSource))
			c.log.Warn("whatsapp.undecryptable", "id", evt.Info.ID, "phone_tail", jsonlog.Tail(phone),
				"from_me", evt.Info.IsFromMe, "unavailable", evt.IsUnavailable, "type", string(evt.UnavailableType))
		}
	case *events.PushNameSetting:
		c.mu.Lock()
		c.me.Name = evt.Action.GetName()
		c.mu.Unlock()
	default:
		c.handleConnection(evt)
	}
}

// oneToOne reports whether a chat is with one person. Groups, status posts,
// broadcast lists, channels, bots and WhatsApp's own notices are not.
func oneToOne(chat types.JID) bool {
	switch chat.Server {
	case types.DefaultUserServer, types.HiddenUserServer, types.HostedServer, types.HostedLIDServer:
		return chat.User != "" && chat.User != "0" && !chat.IsBot()
	}
	return false
}

// altOf is the other address WhatsApp gives for the person in a 1:1 chat.
func altOf(src types.MessageSource) types.JID {
	if src.IsFromMe {
		return src.RecipientAlt
	}
	return src.SenderAlt
}

// phoneOf turns a person's address into their phone. A LID is an opaque id: its
// phone comes with the message, or from what the library has learned before.
func (c *Client) phoneOf(ctx context.Context, person, alt types.JID) (string, bool) {
	for _, jid := range []types.JID{person, alt} {
		if jid.Server == types.DefaultUserServer || jid.Server == types.HostedServer {
			return "+" + jid.User, jid.User != ""
		}
	}
	if person.Server == types.HostedLIDServer {
		person.Server = types.HiddenUserServer
	}
	if c.wa.Store.LIDs == nil || person.Server != types.HiddenUserServer {
		return "", false
	}
	pn, err := c.wa.Store.LIDs.GetPNForLID(ctx, person.ToNonAD())
	if err != nil || pn.IsEmpty() {
		return "", false
	}
	return "+" + pn.User, true
}

func phoneJID(phone string) types.JID {
	return types.NewJID(strings.TrimPrefix(phone, "+"), types.DefaultUserServer)
}

// nameOf is what the person's address book calls a phone, or else what that
// person calls themselves.
func (c *Client) nameOf(ctx context.Context, phone string) string {
	if c.wa.Store.Contacts == nil {
		return ""
	}
	pn := phoneJID(phone)
	jids := []types.JID{pn}
	if c.wa.Store.LIDs != nil {
		if lid, err := c.wa.Store.LIDs.GetLIDForPN(ctx, pn); err == nil && !lid.IsEmpty() {
			jids = append(jids, lid.ToNonAD())
		}
	}
	var saved, own string
	for _, jid := range jids {
		info, err := c.wa.Store.Contacts.GetContact(ctx, jid)
		if err != nil {
			continue
		}
		saved = cmp.Or(saved, info.FullName, info.FirstName)
		own = cmp.Or(own, info.BusinessName, info.PushName)
	}
	return cmp.Or(saved, own)
}

// onMessage takes a message as it arrives, or as it was left for us while we
// were away: WhatsApp delivers both the same way.
func (c *Client) onMessage(ctx context.Context, evt *events.Message) {
	if !oneToOne(evt.Info.Chat) {
		return
	}
	m, voice, ok := c.read(ctx, evt)
	if !ok {
		return
	}
	fresh, err := c.store.Add(ctx, m, voice)
	if err != nil {
		c.log.Error("whatsapp.store_failed", "id", m.ID, jsonlog.Err(err))
	} else if !fresh {
		return
	}
	c.log.Info("whatsapp.message_in", "id", m.ID, "phone_tail", jsonlog.Tail(m.Phone), "kind", m.Kind,
		"from_me", m.FromMe, "chars", len([]rune(m.Text)), "age_s", int(time.Since(m.SentAt).Seconds()))
	c.publish(api.MessageEvent(m))
}

// read turns an event into a message to keep. It reports false for anything
// else, after doing what an edit or a deletion asks for.
func (c *Client) read(ctx context.Context, evt *events.Message) (m messages.Message, voice []byte, ok bool) {
	info := evt.Info
	if time.Since(info.Timestamp) > messages.Keep {
		return m, nil, false
	}
	change := evt.Message.GetProtocolMessage()
	content, isContent := classify(evt.Message)
	if !isContent && change == nil {
		return m, nil, false
	}
	phone, known := c.phoneOf(ctx, info.Chat, altOf(info.MessageSource))
	if !known {
		c.log.Warn("whatsapp.message_unresolved", "id", info.ID, "hint", "WhatsApp gave no phone for this sender")
		return m, nil, false
	}
	if change != nil {
		c.onChange(ctx, change, phone, info.IsFromMe)
		return m, nil, false
	}
	return messages.Message{
		ID: info.ID, Phone: phone, Kind: content.kind, Text: content.text, Seconds: content.seconds,
		Name:   cmp.Or(c.nameOf(ctx, phone), pushName(info)),
		SentAt: info.Timestamp.UTC(), FromMe: info.IsFromMe,
	}, content.voice, true
}

// onChange follows a message's author deleting it for everyone or editing it.
func (c *Client) onChange(ctx context.Context, change *waE2E.ProtocolMessage, phone string, fromMe bool) {
	id := change.GetKey().GetID()
	switch change.GetType() {
	case waE2E.ProtocolMessage_REVOKE:
		done, err := c.store.Delete(ctx, id, phone, fromMe)
		c.failedStore(done, err)
		c.log.Info("whatsapp.message_revoked", "id", id, "known", done)
	case waE2E.ProtocolMessage_MESSAGE_EDIT:
		if edited, ok := classify(change.GetEditedMessage()); ok {
			done, err := c.store.Edit(ctx, id, phone, fromMe, edited.text)
			c.failedStore(done, err)
			c.log.Info("whatsapp.message_edited", "id", id, "known", done)
		}
	}
}

func pushName(info types.MessageInfo) string {
	if info.IsFromMe || info.PushName == "-" {
		return ""
	}
	return info.PushName
}

// onReceipt marks what was read: by the person on their phone, or by whoever
// they wrote to.
func (c *Client) onReceipt(ctx context.Context, evt *events.Receipt) {
	switch evt.Type {
	case types.ReceiptTypeRead, types.ReceiptTypeReadSelf, types.ReceiptTypePlayed, types.ReceiptTypePlayedSelf:
	default:
		return
	}
	if !oneToOne(evt.Chat) {
		return
	}
	phone, ok := c.phoneOf(ctx, evt.Chat, altOf(evt.MessageSource))
	if !ok {
		return
	}
	for _, id := range evt.MessageIDs {
		c.failedStore(c.store.MarkRead(ctx, id, phone, !evt.IsFromMe))
	}
}

// onHistory keeps what the phone hands over when it links this device. Nothing
// of it is announced: it is the past.
func (c *Client) onHistory(ctx context.Context, data *waHistorySync.HistorySync) {
	// The blob brings the phones of its LIDs; the library stores them too, but
	// maybe not in time.
	phones := map[string]types.JID{}
	for _, pair := range data.GetPhoneNumberToLidMappings() {
		if pn, err := types.ParseJID(pair.GetPnJID()); err == nil {
			phones[pair.GetLidJID()] = pn.ToNonAD()
		}
	}
	// Only the first blob starts at the newest message, which is where the
	// count of unread ones applies.
	countUnread := data.GetSyncType() == waHistorySync.HistorySync_INITIAL_BOOTSTRAP
	kept := 0
	for _, conv := range data.GetConversations() {
		chat, err := types.ParseJID(conv.GetID())
		if err != nil || !oneToOne(chat) {
			continue
		}
		alt := phones[conv.GetID()]
		if pn, err := types.ParseJID(conv.GetPnJID()); err == nil && pn.Server == types.DefaultUserServer {
			alt = pn
		}
		unread := uint32(0)
		if countUnread {
			unread = conv.GetUnreadCount()
		}
		msgs := slices.Clone(conv.GetMessages())
		slices.SortStableFunc(msgs, func(a, b *waHistorySync.HistorySyncMsg) int {
			return cmp.Compare(b.GetMessage().GetMessageTimestamp(), a.GetMessage().GetMessageTimestamp())
		})
		for _, item := range msgs {
			web := item.GetMessage()
			evt, err := c.wa.ParseWebMessage(chat, web)
			if err != nil || evt.Message == nil {
				continue
			}
			evt.Info.SenderAlt, evt.Info.RecipientAlt = alt, alt
			m, voice, ok := c.read(ctx, evt)
			if !ok {
				continue
			}
			switch {
			case m.FromMe:
				m.Read = web.GetStatus() >= waWeb.WebMessageInfo_READ
			case unread > 0:
				unread--
			default:
				m.Read = true
			}
			fresh, err := c.store.Add(ctx, m, voice)
			c.failedStore(fresh, err)
			if fresh {
				kept++
			}
		}
	}
	c.log.Info("whatsapp.history", "type", data.GetSyncType().String(), "progress", data.GetProgress(), "kept", kept)
}

func (c *Client) failedStore(_ bool, err error) {
	if err != nil {
		c.log.Error("whatsapp.store_failed", jsonlog.Err(err))
	}
}

type content struct {
	kind    string
	text    string
	seconds *int
	voice   []byte // the AudioMessage, for downloading it later
}

// notContent are the fields of a message that say nothing to a person by
// themselves: plumbing, reactions, votes, and the header that comes before the
// photos of an album.
var notContent = map[protoreflect.Name]bool{
	"messageContextInfo": true, "senderKeyDistributionMessage": true, "fastRatchetKeySenderKeyDistributionMessage": true,
	"protocolMessage": true, "deviceSentMessage": true, "call": true, "chat": true,
	"reactionMessage": true, "encReactionMessage": true, "pollUpdateMessage": true, "pollAddOptionMessage": true,
	"keepInChatMessage": true, "pinInChatMessage": true, "encCommentMessage": true, "encEventResponseMessage": true,
	"secretEncryptedMessage": true, "stickerSyncRmrMessage": true, "callLogMesssage": true, "bcallMessage": true,
	"placeholderMessage": true, "albumMessage": true, "messageHistoryBundle": true, "messageHistoryNotice": true,
	"limitSharingMessage": true, "statusNotificationMessage": true, "requestPhoneNumberMessage": true,
	"groupRootKeyShare": true, "rootSecretDistributeMessage": true,
}

// classify says what a message is to a person. It reports false when it is
// nothing to them.
func classify(m *waE2E.Message) (content, bool) {
	if child := m.GetAssociatedChildMessage().GetMessage(); child != nil {
		// A second copy of a photo or a video in better quality is not news.
		for _, info := range []*waE2E.MessageContextInfo{m.GetMessageContextInfo(), child.GetMessageContextInfo()} {
			switch info.GetMessageAssociation().GetAssociationType() {
			case waE2E.MessageAssociation_HD_IMAGE_DUAL_UPLOAD, waE2E.MessageAssociation_HD_VIDEO_DUAL_UPLOAD,
				waE2E.MessageAssociation_HEVC_VIDEO_DUAL_UPLOAD, waE2E.MessageAssociation_MOTION_PHOTO:
				return content{}, false
			}
		}
		m = child
	}
	switch {
	case m == nil:
		return content{}, false
	case m.GetConversation() != "":
		return content{kind: messages.Text, text: m.GetConversation()}, true
	case m.ExtendedTextMessage != nil:
		return content{kind: messages.Text, text: m.ExtendedTextMessage.GetText()}, true
	case m.AudioMessage != nil:
		out := content{kind: messages.Other, seconds: seconds(m.AudioMessage.GetSeconds())}
		if m.AudioMessage.GetPTT() {
			out.kind = messages.Voice
			out.voice, _ = proto.Marshal(m.AudioMessage)
		}
		return out, true
	case m.ImageMessage != nil:
		return content{kind: messages.Image, text: m.ImageMessage.GetCaption()}, true
	case m.VideoMessage != nil:
		return content{kind: messages.Video, text: m.VideoMessage.GetCaption(), seconds: seconds(m.VideoMessage.GetSeconds())}, true
	case m.PtvMessage != nil:
		return content{kind: messages.Video, seconds: seconds(m.PtvMessage.GetSeconds())}, true
	case m.DocumentMessage != nil:
		return content{kind: messages.Document, text: cmp.Or(m.DocumentMessage.GetCaption(), m.DocumentMessage.GetFileName())}, true
	case m.StickerMessage != nil:
		return content{kind: messages.Sticker}, true
	}
	// Companies write in boxes with buttons; what they say is still text.
	if text := cmp.Or(
		m.GetTemplateMessage().GetHydratedTemplate().GetHydratedContentText(),
		m.GetInteractiveMessage().GetBody().GetText(),
		m.GetButtonsMessage().GetContentText(),
		m.GetListMessage().GetDescription(),
	); text != "" {
		return content{kind: messages.Text, text: text}, true
	}
	found := false
	m.ProtoReflect().Range(func(field protoreflect.FieldDescriptor, _ protoreflect.Value) bool {
		found = !notContent[field.Name()]
		return !found
	})
	return content{kind: messages.Other}, found
}

func seconds(n uint32) *int {
	if n == 0 {
		return nil
	}
	s := int(n)
	return &s
}
