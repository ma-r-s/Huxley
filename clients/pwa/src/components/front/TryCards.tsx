// Front mode "Try this" cards: a few things worth saying to the current
// persona, as a sideways strip above the orb so the orb stays pressable
// while you read. Hidden per persona; the "Try this" link brings them back.

import { useTranslation } from "react-i18next";

// One line of a card: something to say (quoted), something to do, or the
// "then" between two things to say in order.
type Line = { say: string } | { do: string } | { then: true };

interface Card {
  lines: Line[];
  note?: string;
}

const K = "front.tries";

// Keyed by persona name (`?persona=`). Every persona also gets ANY_CARDS.
const CARDS: Record<string, Card[]> = {
  chief: [
    { lines: [{ say: `${K}.chief.weather` }] },
    { lines: [{ say: `${K}.chief.search` }] },
    { lines: [{ do: `${K}.chief.interrupt` }] },
    { lines: [{ say: `${K}.chief.remind` }] },
  ],
  librarian: [
    {
      lines: [
        { say: `${K}.librarian.timer` },
        { then: true },
        { say: `${K}.librarian.book` },
      ],
      note: `${K}.librarian.bookNote`,
    },
    { lines: [{ say: `${K}.librarian.skip` }] },
    { lines: [{ say: `${K}.librarian.left` }] },
  ],
  buddy: [
    { lines: [{ say: `${K}.buddy.octopus` }] },
    { lines: [{ say: `${K}.buddy.timer` }] },
    { lines: [{ say: `${K}.buddy.dragon` }] },
  ],
};
const ANY_CARDS: Card[] = [{ lines: [{ do: `${K}.any.switch` }] }];

export function cardsFor(persona: string): Card[] {
  return [...(CARDS[persona] ?? []), ...ANY_CARDS];
}

export function TryCards({
  persona,
  onHide,
}: {
  persona: string;
  onHide: () => void;
}) {
  const { t } = useTranslation();
  return (
    <section className="hux-front-tries" aria-label={t(`${K}.eyebrow`)}>
      <div className="hux-front-tries-head">
        <span className="hux-front-eyebrow">{t(`${K}.eyebrow`)}</span>
        <button className="hux-front-link" onClick={onHide}>
          {t(`${K}.hide`)}
        </button>
      </div>
      <div className="hux-front-tries-row">
        {cardsFor(persona).map((card, i) => (
          <div className="hux-front-card" key={`${persona}-${i}`}>
            {card.lines.map((line, j) =>
              "say" in line ? (
                <div className="hux-front-say" key={j}>
                  {"\u201c"}
                  {t(line.say)}
                  {"\u201d"}
                </div>
              ) : "do" in line ? (
                <div className="hux-front-do" key={j}>
                  {t(line.do)}
                </div>
              ) : (
                <div className="hux-front-then" key={j}>
                  {t(`${K}.then`)}
                </div>
              ),
            )}
            {card.note && <div className="hux-front-note">{t(card.note)}</div>}
          </div>
        ))}
      </div>
    </section>
  );
}
