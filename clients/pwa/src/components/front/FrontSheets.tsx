// Front mode sheets: persona picker, About (with their name), Report a problem.

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { postFeedback, postName, type FrontPersona } from "../../lib/front.js";

function Sheet({
  eyebrow,
  closeLabel,
  onClose,
  className,
  children,
}: {
  eyebrow: string;
  closeLabel: string;
  onClose: () => void;
  className: string;
  children: ReactNode;
}) {
  // Esc closes, like the Close button (which takes focus on open).
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div
      className={`hux-front-sheet ${className}`}
      role="dialog"
      aria-modal="true"
      aria-label={eyebrow}
    >
      <div className="hux-front-sheet-head">
        <span className="hux-front-eyebrow">{eyebrow}</span>
        <button className="hux-front-close" autoFocus onClick={onClose}>
          {closeLabel}
        </button>
      </div>
      <div className="hux-front-sheet-body">{children}</div>
    </div>
  );
}

export function PersonaSheet({
  personas,
  current,
  onPick,
  onClose,
  disabled,
  saving,
  failed,
  sheetClassName,
}: {
  personas: FrontPersona[];
  current: string;
  onPick: (name: string) => void;
  onClose: () => void;
  // A call or a stream is running: switching would cut it off.
  disabled: boolean;
  // A pick is being saved.
  saving: boolean;
  // The front didn't take the last pick.
  failed: boolean;
  sheetClassName: string;
}) {
  const { t } = useTranslation();
  return (
    <Sheet
      eyebrow={t("front.personas.eyebrow")}
      closeLabel={t("front.personas.close")}
      onClose={onClose}
      className={sheetClassName}
    >
      <h2 className="hux-front-title">{t("front.personas.title")}</h2>
      <p className="hux-front-text dim">{t("front.personas.everywhere")}</p>
      {failed && (
        <p className="hux-front-text" role="alert">
          {t("front.personas.failed")}
        </p>
      )}
      {disabled && (
        <p className="hux-front-text dim">{t("device.persona.disabledHint")}</p>
      )}
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          opacity: disabled ? 0.45 : 1,
          pointerEvents: disabled || saving ? "none" : "auto",
        }}
        aria-disabled={disabled}
        aria-busy={saving}
      >
        {personas.map((p) => {
          const on = p.name === current;
          return (
            <button
              key={p.name}
              className="hux-front-persona"
              disabled={disabled || saving}
              onClick={() => (on ? onClose() : onPick(p.name))}
              aria-pressed={on}
            >
              <span
                style={{ display: "flex", flexDirection: "column", gap: 4 }}
              >
                <span style={{ fontSize: 17 }}>{p.label}</span>
                {p.blurb && (
                  <span
                    style={{
                      fontSize: 13,
                      lineHeight: 1.4,
                      color: "var(--hux-fg-dim)",
                    }}
                  >
                    {p.blurb}
                  </span>
                )}
              </span>
              <span className={`hux-front-persona-dot${on ? " on" : ""}`} />
            </button>
          );
        })}
      </div>
    </Sheet>
  );
}

const SITE_URL = "https://huxley.ma-r-s.com";
const CODE_URL = "https://github.com/ma-r-s/Huxley";

type NameState = "idle" | "saving" | "saved" | "failed";

// What Huxley calls them: theirs to change. Saving restarts their
// Huxley (it learns the name from its persona), so the sheet says so.
function NameField({
  name,
  onRenamed,
}: {
  name: string;
  onRenamed: (name: string) => void;
}) {
  const { t } = useTranslation();
  const [value, setValue] = useState(name);
  const [state, setState] = useState<NameState>("idle");
  const trimmed = value.trim();
  const changed = trimmed !== "" && trimmed !== name;
  const save = async () => {
    if (!changed || state === "saving") return;
    setState("saving");
    const kept = await postName(trimmed);
    if (kept === null) {
      setState("failed");
      return;
    }
    setValue(kept);
    onRenamed(kept);
    setState("saved");
  };
  return (
    <div className="hux-front-name">
      <label className="hux-front-text dim" htmlFor="hux-front-name">
        {t("front.about.nameLabel")}
      </label>
      <div className="hux-front-name-row">
        <input
          id="hux-front-name"
          className="hux-front-input"
          value={value}
          maxLength={40}
          autoComplete="given-name"
          autoCapitalize="words"
          enterKeyHint="done"
          onChange={(e) => {
            setValue(e.target.value);
            if (state !== "saving") setState("idle");
          }}
          onKeyDown={(e) => {
            // Not while an input method is still composing the word.
            if (e.key === "Enter" && !e.nativeEvent.isComposing) void save();
          }}
        />
        <button
          className="hux-front-btn"
          disabled={!changed || state === "saving"}
          onClick={() => void save()}
        >
          {state === "saving"
            ? t("front.about.nameSaving")
            : t("front.about.nameSave")}
        </button>
      </div>
      {state === "saved" && (
        <p className="hux-front-text dim" role="status">
          {t("front.about.nameSaved")}
        </p>
      )}
      {state === "failed" && (
        <p className="hux-front-text" role="status">
          {t("front.about.nameFailed")}
        </p>
      )}
    </div>
  );
}

export function AboutSheet({
  name,
  onRenamed,
  privacyUrl,
  onClose,
  sheetClassName,
}: {
  name: string;
  onRenamed: (name: string) => void;
  privacyUrl: string;
  onClose: () => void;
  sheetClassName: string;
}) {
  const { t } = useTranslation();
  // New tab: following a link in place would drop the voice socket (and,
  // in a home-screen app, leave it).
  const link = (href: string, label: string) => (
    <a
      className="hux-front-a"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
    >
      {label}
    </a>
  );
  return (
    <Sheet
      eyebrow={t("front.about.eyebrow")}
      closeLabel={t("front.about.close")}
      onClose={onClose}
      className={sheetClassName}
    >
      <h2 className="hux-front-title">{t("front.about.title")}</h2>
      <p className="hux-front-lede">{t("front.about.story1")}</p>
      <p className="hux-front-text">{t("front.about.story2")}</p>
      <p className="hux-front-text">{t("front.about.story3")}</p>
      <p className="hux-front-text">{t("front.about.story4")}</p>
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {link(SITE_URL, t("front.about.site"))}
        {link(CODE_URL, t("front.about.code"))}
        {link(privacyUrl, t("front.about.privacy"))}
      </div>
      <NameField name={name} onRenamed={onRenamed} />
    </Sheet>
  );
}

type SendState = "idle" | "sending" | "sent" | "failed";

export function FeedbackSheet({
  persona,
  getTurnId,
  onClose,
  sheetClassName,
}: {
  persona: string;
  // Read at send time: the latest turn id the socket has seen.
  getTurnId: () => string | null;
  onClose: () => void;
  sheetClassName: string;
}) {
  const { t } = useTranslation();
  const [note, setNote] = useState("");
  const [state, setState] = useState<SendState>("idle");
  const send = async () => {
    const text = note.trim();
    if (text === "" || state === "sending") return;
    setState("sending");
    const ok = await postFeedback({
      note: text,
      persona,
      turn_id: getTurnId(),
    });
    setState(ok ? "sent" : "failed");
    if (ok) setNote("");
  };
  return (
    <Sheet
      eyebrow={t("front.feedback.eyebrow")}
      closeLabel={t("front.feedback.close")}
      onClose={onClose}
      className={sheetClassName}
    >
      <h2 className="hux-front-title">{t("front.feedback.title")}</h2>
      {state === "sent" ? (
        <p className="hux-front-lede">{t("front.feedback.thanks")}</p>
      ) : (
        <>
          <textarea
            className="hux-front-textarea"
            value={note}
            maxLength={2000}
            aria-label={t("front.feedback.label")}
            placeholder={t("front.feedback.placeholder")}
            onChange={(e) => setNote(e.target.value)}
          />
          {state === "failed" && (
            <p className="hux-front-text">{t("front.feedback.failed")}</p>
          )}
          <button
            className="hux-front-btn"
            disabled={note.trim() === "" || state === "sending"}
            onClick={() => void send()}
          >
            {state === "sending"
              ? t("front.feedback.sending")
              : t("front.feedback.send")}
          </button>
        </>
      )}
    </Sheet>
  );
}
