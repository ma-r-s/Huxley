# Writing a Skill

A Huxley skill is a Python package that teaches the agent to do something new — play music, control lights, send messages, query an API. This document is for skill authors.

For the conceptual model, see [`../concepts.md`](../concepts.md). For a full worked example, see [`audiobooks.md`](./audiobooks.md). For an honest map of which skill ideas fit the framework today and where the real limits are, see [`../extensibility.md`](../extensibility.md).

> **SDK status**: the Huxley SDK (`huxley_sdk`) lives at `server/sdk/`. Skill authors import from it: `from huxley_sdk import Skill, ToolDefinition, ToolResult, SkillContext`. First-party skills live under `server/skills/<name>/` and are loaded via `huxley.skills` entry points exactly like a third-party skill would be. Their layout is the canonical reference for the structure described below.

## The Skill protocol

Skills are structurally typed (PEP 544 `Protocol`), not nominal subclasses. Implement the interface and the registry accepts you — no inheritance required.

```python
from huxley_sdk import Skill, ToolDefinition, ToolResult

class MySkill:
    @property
    def name(self) -> str: ...

    @property
    def tools(self) -> list[ToolDefinition]: ...

    async def handle(self, tool_name: str, args: dict[str, Any]) -> ToolResult: ...

    async def setup(self) -> None: ...
    async def teardown(self) -> None: ...
```

- **`name`** — unique identifier for logging and registry lookups.
- **`tools`** — list of tool schemas exposed to the LLM (see below).
- **`handle`** — dispatch entry point. Route on `tool_name`.
- **`setup`** / **`teardown`** — lifecycle hooks. Load catalogs in `setup`, persist state in `teardown`.

**If `setup` raises**, the framework logs `skill.setup_failed`, disables your skill, and starts the persona without it: one broken skill never takes the others down. The disabled skill's `teardown()` runs right away and the `ctx.background_task`s its setup started are cancelled, so write `teardown` to be safe after a `setup` that raised partway or never ran (check what `setup` assigned; don't `assert` it). Its tools stay in the session, because the persona prompt may name them and a model told about a capability with no tool behind it can claim it acted; a call to one gets an error tool output that the model apologizes for out loud. The skill stays disabled until the persona reloads or the server restarts. For failures you expect (missing credentials, a service that is down), prefer logging and degrading inside `setup` over raising: the telegram skill does that for missing credentials.

## Anatomy of a tool definition

```python
ToolDefinition(
    name="search_audiobooks",
    description="Searches the user's local audiobook library by title or author.",
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search text (title, author, or partial name)",
            }
        },
        "required": ["query"],
    },
)
```

- **`name`** — globally unique across all skills enabled in a persona. Registration fails loudly on collisions.
- **`description`** — **written in the persona's language**. The LLM uses it to decide when to call the tool. Vague descriptions cause bad dispatch; precise descriptions are worth their weight.
- **`parameters`** — standard JSON Schema. The LLM fills these from conversation context.

### Multilingual descriptions

A skill that supports multiple personas may need to expose its tool descriptions in multiple languages. The convention (still being designed): the skill receives the persona's `language` in its context at `setup()` and returns the appropriate description set. For now (single-language Huxley deployments), hardcode the description in the language your target persona uses.

## Returning results

Tools return a `ToolResult`:

```python
ToolResult(
    output=json.dumps({"results": [...], "message": "Found 3 books"}),
)
```

- **`output`** is JSON text sent back to the LLM as the function-call output. The LLM narrates it to the user.
- **`side_effect`** _(optional)_ is a `SideEffect` the framework runs around the model's response. Skills with no side effect leave it `None`. Available kinds:
  - `AudioStream(factory, on_complete_prompt?, completion_silence_ms?, content_type?)` — long-running PCM stream (audiobook playback). Factory fires at the turn's terminal barrier. `content_type` defaults to `ContentType.NONMIXABLE` (spoken-word — an injected turn hard-cancels the stream). Set to `ContentType.MIXABLE` for music / ambience so the framework ducks it under an injected turn instead of cutting it. Today all shipped content is NONMIXABLE; MIXABLE is wired end-to-end and ready for the first music skill.
    Set `loudness_key` (one key per source: `"radio:<station>"`) for content whose level you don't control: the framework levels it to -20 LUFS with no added latency, past the first `preroll_ms` (your earcon, played as is). See [`../sounds.md`](../sounds.md#loudness).
  - `PlaySound(pcm)` — short one-shot chime that plays just before the model's response audio (used by info tools that want a sonic intro — e.g. news chime). See [`docs/sounds.md`](../sounds.md).
  - `CancelMedia()` — stop the running media task immediately and for good (pause/stop tools). A press only pauses the stream and the framework resumes it after the turn, so a stop tool must return this even though the stream is already silent.
  - `SetVolume(level)` — forward a volume change to the client.

### Info tools vs side-effect tools

| Kind                         | `side_effect`          | Examples                                     | Framework behavior                                                                                                                            |
| ---------------------------- | ---------------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| **Info (no chime)**          | `None`                 | `search_audiobooks`, `get_current_time`      | Coordinator requests a follow-up response so the model can narrate the result. Multi-round chained turn.                                      |
| **Info (with chime)**        | `PlaySound(pcm)`       | `get_news`                                   | Same as above + the chime is sent right after `request_response()`, hitting the WebSocket ahead of the model's audio (FIFO).                  |
| **Audio-stream side-effect** | `AudioStream(factory)` | `play_audiobook`, `audiobook_control` (seek) | Coordinator latches the AudioStream; after the model's terminal `response.done`, the factory fires and streams PCM through the audio channel. |

The model is told (via the tool description) to **pre-narrate** the side effect — e.g. _"Putting on the book for you."_ or _"a ver, un momento"_ — _before_ calling the tool. The framework guarantees the narration plays before the factory does.

The flip side: an audio-stream tool gets **no follow-up round**, so nothing in its `output` is ever spoken. If the user needs to hear the tool's answer ("what song is this?"), return it as an info tool (`side_effect=None`). The stream the question's press paused comes back after the answer on its own. If a *new* stream should follow an answer, don't ask the model to do both in one reply (it sometimes skips the speech and goes straight to the tool: measured 1 in 3); instead queue `ctx.inject_turn("call <stream tool> now, say nothing")`. The coordinator drains it once the answer's turn has ended, so the stream starts after the spoken answer.

**Your factory is called again to resume.** The framework pauses a playing stream by cancelling its iterator (your `finally` runs) when the user presses to talk, while no client is connected, or while a call or an injected turn holds the speaker, and calls `factory()` again afterward. Read live state on every call (a saved position), restart a live feed, and play a start earcon only on the first call. A call after the stream finished on its own never happens.

### Loading sound files

The SDK ships `huxley_sdk.audio.load_pcm_palette(directory, roles)` for skills that bundle WAV files (chimes, tones). It expects PCM16 / 24 kHz / mono and silently skips wrong-format files — wrong-format would play as garbage through the channel anyway. Both audiobooks (`book_start.wav`, `book_end.wav`) and news (`news_start.wav`) use it.

### The factory closure pattern

For tools that compute a parameter at dispatch time (e.g. a rewound position), capture the value in a closure rather than persisting it eagerly:

```python
def _build_factory(self, book_id: str, path: str, start_position: float):
    async def stream():
        bytes_read = 0
        try:
            async for chunk in self._player.stream(path, start_position=start_position):
                bytes_read += len(chunk)
                yield chunk
        finally:
            elapsed = bytes_read / BYTES_PER_SECOND
            await self._storage.save_audiobook_position(
                book_id, start_position + elapsed,
            )
    return stream
```

Why: if the turn is interrupted before the framework invokes the factory, the closure is never executed and storage stays at the last actually-played position. The skill never writes the new position eagerly during dispatch. This gives interrupt-atomicity without a transaction model.

## Persona constraints — what your skill should respect

Some personas declare behavioral constraints (see [`../concepts.md#constraint`](../concepts.md#constraint)). Skills targeting those personas should honor them. The current constraint set:

### `never_say_no`

If the persona enables `never_say_no`, your skill must not return dead-end negatives. Every tool response must include a `message` field with a constructive alternative or a clarifying question.

❌ Bad:

```python
return ToolResult(output=json.dumps({"error": "Not found"}))
```

✅ Good (in the persona's language):

```python
return ToolResult(output=json.dumps({
    "results": [],
    "message": "I don't have that exact book. The closest match is 'Cien años de soledad'. Would you like that?",
    "closest_match": {"id": "...", "title": "Cien años de soledad"},
}))
```

The LLM reads this and offers the alternative naturally. See [`../personas/abuelos.md`](../personas/abuelos.md) for the canonical worked example of `never_say_no` in production.

### `confirm_destructive`

If the persona enables `confirm_destructive`, any tool that performs an irreversible action should either:

- Take an explicit `confirmed: true` parameter, OR
- Have a separate "preview" tool that returns "what would happen if I did this," letting the model ask before calling the real action.

### `child_safe`

If your skill could surface adult or profane content (search results, news headlines, etc.), apply filtering when this constraint is active.

### `echo_short_input`

Prompt-level only, no skill action required. The model echoes very short inputs back to the user before acting, except clear short commands (_"pausa"_, _"siguiente"_), asking for something by name (_"pon la radio"_, _"pon <nombre>"_) and answers to a question it just asked, which run directly. Your tool descriptions should list the short phrases that map to each action (_"sigue"_ is `resume`, not `next`) so a single word resolves unambiguously.

### `confirm_if_unclear`

Prompt-level only, no skill action required. For actions that are easy to undo (playing, pausing, searching, volume) the model acts on its best guess and lets the user correct it; it asks one clarifying question first only for actions that can't be undone or reach other people. So a search tool should return its runners-up (the spotify skill's `alternatives`): after _"no"_ the model can pick one instead of repeating the same guess. Don't put example names (artists, genres) in tool descriptions: a model that misheard uses them as its guess.

### Forward-compatibility

A skill that doesn't know about a future constraint just won't handle it specially. The framework injects the matching system-prompt language regardless, so the LLM can still steer correctly. Skills opt in to constraint-aware behavior; they don't have to.

## Using a Catalog

If your skill ships personal-content items (audiobooks, radio stations, contacts, recipes, anything the user owns and refers to by name), use the SDK's `Catalog` primitive instead of rolling your own fuzzy match + prompt formatter. It's the framework's headline ergonomic for the personal-content + LLM-dispatch pattern.

```python
from huxley_sdk import Catalog, Hit, Skill, SkillContext, ToolResult

class RecipesSkill:
    @property
    def name(self) -> str:
        return "recipes"

    async def setup(self, ctx: SkillContext) -> None:
        self._catalog = ctx.catalog()
        for recipe in scan_recipes(ctx.persona_data_dir / "recipes"):
            await self._catalog.upsert(
                id=recipe["id"],
                fields={"title": recipe["title"], "cuisine": recipe["cuisine"]},
                payload={"path": recipe["path"], "duration_min": recipe["duration_min"]},
            )

    async def handle(self, tool_name: str, args: dict) -> ToolResult:
        if tool_name == "play_recipe":
            hits = await self._catalog.search(args["query"], limit=1)
            if hits and hits[0].score > 0.5:
                top = hits[0]
                return ToolResult(output=json.dumps({"title": top.fields["title"]}))
            return ToolResult(output=json.dumps({"error": "no_match"}))

    def prompt_context(self) -> str:
        return self._catalog.as_prompt_lines(
            limit=50,
            header="Recetas disponibles",
            line=lambda h: f'- "{h.fields["title"]}" ({h.fields["cuisine"]})',
        )
```

**What you get for free**:

- **Accent-insensitive matching** for Spanish (`"garcia"` matches `"García"` cleanly). Symmetric — applied on both sides at insert and query.
- **Deterministic scoring** via `SequenceMatcher` ratio across fields, max-across-fields. Same algorithm the audiobooks skill used pre-Catalog, so refactoring onto Catalog is drop-in.
- **Consistent `as_prompt_lines` output** across every personal-content skill — the LLM sees the same shape from `audiobooks`, `recipes`, `contacts`, etc., so its prompt-pattern recognition transfers.
- **Stable API** for a future SQLite FTS5 backend swap when a skill genuinely needs persistence or 10k+ scale.

**Confidence threshold lives in the skill, not the Catalog.** `catalog.search()` returns scored hits; the skill decides what counts as "good enough" (audiobooks uses `> 0.5` for resolve, `> 0.3` for the broader search-results listing). This separation lets each skill tune its own UX without bending the primitive.

**Catalog is for skill-owned data**, not framework state. Don't put cached HTTP responses or session-scoped state in a Catalog — those have different lifecycle and access patterns. The news skill's TTL cache, for example, is a plain dict and stays a plain dict.

See [`audiobooks.md`](./audiobooks.md) for a full worked example.

## Optional: `prompt_context()` for baseline awareness

Some questions don't need a tool call — they need the LLM to already know. _"What books do you have?"_ is the canonical example: if the catalog is already in the session prompt, the LLM can answer immediately without round-tripping through `search_audiobooks`.

Skills that want to contribute baseline context to every session prompt implement `prompt_context()`. The simplest implementation is `return self._catalog.as_prompt_lines(...)` (see "Using a Catalog" above); skills that don't have a Catalog can build the string by hand.

**How it's wired**: at session connect time, the framework iterates registered skills and collects any non-empty `prompt_context()` strings, appending them to the system prompt before sending `session.update`.

**In the Skill protocol with an empty default** — skills that don't override it contribute nothing.

**Scaling rule**: keep each skill's context under a few hundred tokens. For collections that would blow past that (thousands of items), the framework will eventually grow a search-tool delivery mode on Catalog; today, just trim with `limit=N`.

**When _not_ to use it**: don't dump state that changes frequently — the context is only refreshed on session connect, not mid-conversation.

## Persistent state — `ctx.storage`

Skills that need data to survive across sessions or server restarts use `ctx.storage`, a per-skill KV adapter namespaced on the skill's name (so two skills can both store `last_id` without colliding). The framework wraps SQLite in WAL mode under the hood — skills see only a flat string-valued KV API.

```python
class SkillStorage(Protocol):
    async def get_setting(self, key: str, default: str | None = None) -> str | None: ...
    async def set_setting(self, key: str, value: str) -> None: ...
    async def list_settings(self, prefix: str = "") -> list[tuple[str, str]]: ...
    async def delete_setting(self, key: str) -> None: ...
```

**Composite keys are the vocabulary for richer data.** The API is intentionally flat — no nested types, no schema. Skills that store families of entries use colon-separated keys:

```python
# Timer persistence (skills/timers):
await ctx.storage.set_setting(f"timer:{timer_id}", json.dumps({...}))

# Audiobook progress (skills/audiobooks uses a dedicated table, but a future
# skill without migration access would do):
await ctx.storage.set_setting(f"position:{book_id}", str(seconds))
```

**`list_settings(prefix)`** enumerates every `(key, value)` whose key starts with `prefix`. Keys are returned WITHOUT the skill's namespace prefix. Use this for restore-on-boot patterns where `setup()` needs to see every `timer:*` entry.

```python
async def setup(self, ctx: SkillContext) -> None:
    for key, value in await ctx.storage.list_settings("timer:"):
        entry = json.loads(value)
        # ... reschedule the task via ctx.background_task
```

**`delete_setting(key)`** removes an entry outright. Prefer this over `set_setting(key, "")`: an empty-string tombstone would leak into every `list_settings` caller and force filter logic at every read. SQL `LIKE` queries escape `%` and `_` in the caller's prefix so keys containing those characters don't accidentally glob.

**Schema versioning**: if you persist JSON, include a `"v": 1` field from day one. Shape changes are inevitable; a version byte costs nothing and makes the first migration tractable instead of best-guess.

**When _not_ to use `ctx.storage`**:

- Large binary blobs — it's a string KV, not a file system. Use `ctx.persona_data_dir` for files.
- High-frequency writes — every `set_setting` is a SQLite commit. Fine for user events ("bookmark position on turn end"), not fine for per-frame state.

## Per-skill secrets — `ctx.secrets`

Skills that need API keys, OAuth tokens, or other credentials use `ctx.secrets`, an async `get/set/delete/keys` API backed by a JSON file at `<persona.data_dir>/secrets/<skill_name>/values.json`. The file is a flat `dict[str, str]`, perms `0700` on the dir and `0600` on the file. The persona's data dir is gitignored, so secrets never enter git.

```python
class SkillSecrets(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def keys(self) -> list[str]: ...
```

```python
async def setup(self, ctx: SkillContext) -> None:
    self._api_key = await ctx.secrets.get("api_key")
    if self._api_key is None:
        await ctx.logger.awarning("myskill.api_key_missing", hint="...")
```

**Nested data — the OAuth-blob convention.** The on-disk shape is always a flat `dict[str, str]`. Skills that need to persist nested OAuth state JSON-encode the dict themselves into a single key:

```python
state = {"access_token": "...", "refresh_token": "...", "expires_at": 1735689600}
await ctx.secrets.set("oauth_state", json.dumps(state))

# Later, with corruption recovery:
raw = await ctx.secrets.get("oauth_state")
try:
    state = json.loads(raw) if raw else None
except json.JSONDecodeError:
    state = None
    await ctx.secrets.delete("oauth_state")  # force re-auth
```

A future SDK release will add `ctx.secrets.set_json` / `get_json` typed accessors that wrap `set/get` with `json.dumps/json.loads`. The on-disk bytes are identical, so it's a purely additive change — code using `set/get` today keeps working.

## Optional class-level metadata — `config_schema` + `data_schema_version`

Two optional class-level attributes the framework reads via `getattr` (skills that don't declare them get the documented defaults):

```python
class MySkill:
    config_schema: ClassVar[dict | None] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "safesearch": {"type": "string", "enum": ["off", "moderate", "strict"]},
            "api_key": {"type": "string", "format": "secret"},
        },
    }
    data_schema_version: ClassVar[int] = 1
```

- **`config_schema`** — JSON Schema 2020-12 describing the user-tunable fields the skill consumes from `ctx.config`. v2's PWA Skills panel will render forms from this. Two custom extensions: `"format": "secret"` routes a string field to `ctx.secrets` (PWA renders password input); `"x-huxley:help"` carries markdown help text shown next to the field. The schema describes the **post-merge** view of `ctx.config` — the framework merges per-language `i18n.<lang>` overrides before the skill sees the dict. Skills with complex configs (i18n maps, list-of-records, contact dicts) leave it `None`; v2 falls back to "edit YAML directly."
- **`data_schema_version`** — bump on incompatible change to your skill's persisted shape (`ctx.storage` keys, `ctx.secrets` values). Persisted in the persona's `schema_meta` table. The runtime logs `skill.schema.upgrade_needed` / `skill.schema.downgrade_detected` on mismatch and writes the new declared version after setup; v1 does NOT auto-migrate (your CHANGELOG instructs the user). v2's PWA will gate cross-major upgrades behind explicit confirmation.

See [`docs/skill-marketplace.md`](../skill-marketplace.md) for the full convention. The `huxley-skill-search` skill is the first first-party adopter (declares `config_schema` for `safesearch`).

## Proactive speech — `ctx.inject_turn`
> ℹ️ **Shipped (Stages 1c.3 + 1d, T1.44).** Queue, dedup, three priority tiers, waiting for a listener with an optional `expires_after`, and `inject_turn_and_wait` reporting what became of the turn (`InjectOutcome`). Not shipped: an "acknowledged" outcome (the user reacted to it); a skill that needs one listens for its own tool call, as reminders do with `acknowledge_reminder`.

Some skills need to speak without the user asking first: a medication reminder fires at 9am; a message from family arrives; an appointment is 30 minutes away. The framework's turn loop normally only runs on user PTT, but `ctx.inject_turn` lets a skill inject a synthetic turn from outside.

```python
# Inside a skill's setup or background task:
await self._ctx.inject_turn("Es hora de la pastilla de las nueve.")
```

**Behavior**:

- **Idle (no turn in progress, a client connected)**: fires immediately. Any playing content stream (audiobook, radio) is preempted via FocusManager: the LLM narrates the prompt in persona voice, then the framework releases focus and a stream that allows it comes back.
- **Busy (a user or synthetic turn is in progress)**: the request is **queued**. It drains automatically when a turn ends without spawning a content stream. This protects against dropped reminders when the user happens to PTT at the moment a timer fires.
- **No voice session (a reconnect, about every 50 minutes, or an outage)**: queued as well, and fired when the session is back.
- **Nobody listening (the walkie off Wi-Fi or rebooting, a server just started)**: queued, and said when a client connects (T1.44). Waiting turns are said one at a time (the next starts once the client has played the previous one), the most urgent tier first (`PREEMPT`, `BLOCK_BEHIND_COMMS`, `NORMAL`) and in order within a tier.
- **Cut off**: a turn the client didn't hear whole (it left or reconnected mid-sentence, or before playing it all; the voice session dropped) goes back to the head of the queue and is said again in full; the model is told it wasn't heard. A press while it plays counts as heard; a press before it started playing (it was queued behind an answer) puts it back, after the user's turn.

**Expiry** (optional `expires_after`):

```python
from datetime import timedelta

await self._ctx.inject_turn(
    "Es hora de la pastilla de las nueve.",
    expires_after=timedelta(minutes=15),  # not worth saying later than that
)
await self._ctx.inject_turn(prompt, expires_after=None)  # say it whenever it can be heard
```

How long the turn stays worth saying while it waits, counted from the call. The default, `DEFAULT_INJECT_EXPIRY` (10 minutes), covers a server restart and a Wi-Fi blip with room to spare; pass your own when your content lives longer (a message from family: `None`) or shorter. It only applies while the turn waits: a turn being said is never cut for it, and one cut off after its deadline is not said again. A turn that waited past its expiry is never said; `inject_turn_and_wait` returns `EXPIRED` so you can record the miss (the reminders skill marks the reminder missed, and the next conversation mentions it).

**Dedup** (optional `dedup_key`):

```python
await self._ctx.inject_turn(
    "Es hora de la pastilla de las nueve.",
    dedup_key="med_9am_2026-04-19",
)
```

`dedup_key` is an opaque string identifying the logical event. If a waiting entry already has the same key, the new request **replaces** it in its place (last-writer-wins; the replaced one resolves `DROPPED`). If a turn with that key is being said, or was just said and the client is still playing it, the new request is **dropped**: repeating it while the user hears it would just stack. Skip `dedup_key=None` (default) to bypass dedup. Don't use one key for content that accumulates (a second burst of messages would replace the first unheard).

**Priority** (optional `priority`):

```python
from huxley_sdk import InjectPriority

# Social / routine: wait for a quiet moment (default is NORMAL).
await self._ctx.inject_turn(
    "Carlos te escribió.",
    dedup_key="msg_12345",
    # priority=InjectPriority.NORMAL — the default
)

# User-set timer: preempt an audiobook, but wait behind an active call.
await self._ctx.inject_turn(
    "Tu temporizador de 10 minutos terminó.",
    dedup_key="timer_42",
    priority=InjectPriority.BLOCK_BEHIND_COMMS,
)

# Unconditional urgent: preempt everything including live calls.
# Reserved for true top-severity (rare). Interrupts a Telegram call.
await self._ctx.inject_turn(
    "¡Alarma de incendios!",
    priority=InjectPriority.PREEMPT,
)
```

Three tiers, ordered by urgency:

- **`NORMAL`** (default) — queues behind everything. Drains when a turn ends WITHOUT a pending content stream AND no active COMMS claim. Right for social reminders, inbound-message announcements, chatter that can wait for the next quiet moment.
- **`BLOCK_BEHIND_COMMS`** — preempts CONTENT (audiobooks pause via patience and resume after; radio ducks or pauses per `ContentType`), but queues behind COMMS claims (active calls). Fires at claim-end. Right for the vast majority of "urgent enough to interrupt the book" cases — cooking timers, medication reminders, doorbell announcements, severity-tiered notifications. Interrupting a live phone call for these would be wrong UX.
- **`PREEMPT`** — preempts everything below DIALOG. A live Telegram call gets its claim ended with `PREEMPTED`; the reminder narrates. Use sparingly — reserved for genuinely top-severity events (fire alarm, evacuation, similar). Most skills that reach for this actually want `BLOCK_BEHIND_COMMS`.

None of the tiers barge into a user mid-speech. The queue always waits for turn-end; priority only decides content-vs-queue and claim-vs-queue at that boundary, never the user's right to finish a sentence. If a user is speaking when an alert fires, it queues and drains at the end of whatever turn follows (including any tool-call follow-up rounds).

**What `prompt` should contain**: an instruction for the LLM, not the literal words to speak. The persona prompt + the persona's voice transform your instruction into the actual utterance. For a medication reminder, `"Es hora de la pastilla de las nueve"` is fine — the LLM narrates that verbatim or close to it; for something needing more context, `"Dile al usuario que su hijo Carlos mandó un mensaje que dice '<text>', pregúntale si quiere escucharlo"` works too.

**Knowing whether it was heard**: use `inject_turn_and_wait` (below), from a task of your own:

```python
outcome = await self._ctx.inject_turn_and_wait(
    "Es hora de la pastilla de las nueve.",
    dedup_key="med_9am_2026-04-18",
    priority=InjectPriority.BLOCK_BEHIND_COMMS,
    expires_after=timedelta(minutes=15),
)
if outcome is InjectOutcome.EXPIRED:
    ...  # nobody could hear it in time: record the miss
```

**Don't build retry into the call itself.** If your skill needs retry-until-acknowledged semantics (medication reminders), schedule your own retries (`ctx.background_task`), counted from the outcome: the reminders skill schedules the next nag 5 minutes after the previous one was `DELIVERED`, not after it was fired, since it may have waited for the walkie.

**Who narrates**: the LLM, in persona voice. Your `prompt` is the instruction (what to say), not the rendered speech. Same pattern as audiobook's `AudioStream.on_complete_prompt`.

### Blocking variant — `ctx.inject_turn_and_wait`

> ℹ️ **Shipped.** Use when you need to know what became of the turn, or to announce something and then immediately start audio bridging.

```python
outcome = await self._ctx.inject_turn_and_wait(
    "Llamada de María, contestando.",
    priority=InjectPriority.BLOCK_BEHIND_COMMS,
    expires_after=timedelta(seconds=30),
)
if outcome is InjectOutcome.DELIVERED:
    await self._ctx.start_input_claim(InputClaim(...))
```

`inject_turn_and_wait` fires the same injected turn as `inject_turn` (same `dedup_key`, `priority` and `expires_after`) and returns an `InjectOutcome` once its fate is known:

- `DELIVERED`: the client played it to the end (the server confirms it with a WebSocket ping), or the user pressed to talk while it played. Bridged audio started now doesn't cut the announcement off.
- `EXPIRED`: `expires_after` ran out while it waited for a listener; it was never said in full.
- `DROPPED`: a same-key turn replaced it, a same-key turn was already being said, you cancelled the wait, it went unheard 5 times (a flapping link, a failing provider), or the persona shut down.
- `QUEUED`: only when awaited where waiting would deadlock (below): the turn is queued as with `inject_turn` and its fate isn't reported.

It waits through a turn in progress, a voice reconnect and an absent client alike, as long as `expires_after` allows, so call it from a task of your own (`ctx.background_task`, a transport callback task), not inline where something waits on you. **Cancelling** the call withdraws a turn still waiting (`DROPPED`); one already being said finishes. The reminders skill cancels a waiting fire when the user acks or snoozes it.

**Where it can't wait**: awaited in a tool handler of the turn in progress (the turn ends only after your handler returns) or in your `setup()` / `reconfigure()` (at boot the turn would wait for the walkie, whose connection waits for your setup), it queues the turn and returns `QUEUED` at once. Tasks you spawn from there can wait. Don't await it in a client-event handler either (it runs in the server's receive loop): spawn a task, as the system skill does.

**When to use it**: any skill that must announce an event and then immediately claim the mic or start an audio source, or that acts on whether the user heard it (reminders mark an unheard one missed). The `telegram` inbound-call flow announces the caller this way, and hangs up with a "missed call" turn when nobody heard it in 30 s.

**When not to use it**: fire-and-forget notices. `inject_turn` (non-blocking) is correct for timers, news alerts, and anything whose outcome you won't act on.

## Supervised background tasks — `ctx.background_task`

> ℹ️ **Shipped (T1.4 Stage 3).** Use this instead of
> `asyncio.create_task` for any long-running work. The framework
> sees crashes, restarts within budget, and cancels everything at
> shutdown.

Skills that schedule proactive events or listen for external input need long-running tasks. Don't spawn `asyncio.create_task` directly — the framework can't see crashes and your scheduler will silently die.

```python
from huxley_sdk import BackgroundTaskHandle, PermanentFailure, SkillContext

class MySkill:
    async def setup(self, ctx: SkillContext) -> None:
        self._ctx = ctx
        # Long-running scheduler — auto-restart if it crashes.
        self._scheduler: BackgroundTaskHandle = ctx.background_task(
            "scheduler",
            self._scheduler_loop,
            on_permanent_failure=self._on_scheduler_dead,
        )

    async def _scheduler_loop(self) -> None:
        while True:
            due = await self._next_due()
            await asyncio.sleep(max(0, (due.when - now()).total_seconds()))
            await self._ctx.inject_turn(due.prompt)

    async def _on_scheduler_dead(self, failure: PermanentFailure) -> None:
        # Restart budget exhausted — surface to user / page on-call / etc.
        ...
```

**Signature**:

```python
ctx.background_task(
    name: str,                        # unique within the supervisor pool
    coro_factory: Callable[[], Coroutine[Any, Any, None]],
    *,
    restart_on_crash: bool = True,    # False for one-shot tasks (e.g. timers)
    max_restarts_per_hour: int = 10,  # rate limit before declaring permanent failure
    on_permanent_failure: Callable[[PermanentFailure], Awaitable[None]] | None = None,
) -> BackgroundTaskHandle
```

**What you get**:

- **Crash logs** via `aexception` (full traceback, `name`, `restart_count`).
- **Automatic restart** with exponential backoff (2s, 4s, 8s, ..., capped at 60s).
- **Permanent failure** when crashes exceed `max_restarts_per_hour` within a 1-hour window: a `dev_event("background_task_failed", ...)` fires for the client, and your `on_permanent_failure` callback (if provided) is invoked with a `PermanentFailure` dataclass. The supervisor then drops the task — your callback is the place to reschedule it differently or surface the failure.
- **Coordinated shutdown**: every supervised task is cancelled at framework shutdown. Skills don't need to track tasks for cleanup; the supervisor's pool owns lifecycle.

**One-shot vs long-running**:

- One-shot tasks (the timers skill is the canonical example) pass `restart_on_crash=False`. Restarting a fired-too-early reminder makes no sense — it would re-sleep for the original duration, fire late, and confuse the user. The cost of `restart_on_crash=False` is "a crashed timer is a lost reminder, logged once."
- Long-running tasks (scheduler loops, webhook listeners) keep the default `True` — they should survive transient errors.

**Pre-shutdown cancel**: if your skill wants to cancel a specific task before framework shutdown (a `cancel_timer` tool, say), hold the returned `BackgroundTaskHandle` and call `.cancel()`. Otherwise rely on the supervisor's bulk cancel.

## Client events — `ctx.subscribe_client_event`

Hardware buttons, sensor data, client-side state transitions — anything the client wants the server to know about beyond audio. Clients emit `{"type": "client_event", "event": "<namespaced-key>", "data": {...}}`. Skills subscribe by key.

```python
async def setup(self, ctx: SkillContext) -> None:
    ctx.subscribe_client_event("calls.panic_button", self._on_panic)

async def _on_panic(self, data: dict[str, Any]) -> None:
    await self._ctx.inject_turn(
        "Llamando a Mario", priority=InjectPriority.PREEMPT,
    )
    # ... dial out via the telegram skill or whatever transport ...
```

**Namespace your keys as `<skill-name>.<event>`.** The framework reserves `huxley.*` for its own telemetry; skills shouldn't subscribe to those. Multiple skills can subscribe to the same key — all run **concurrently** via `asyncio.gather` and are **exception-isolated**: a handler raising doesn't block other handlers, and the failure is logged at `client_event.handler_failed` without disrupting the message-dispatch loop.

**Subscriptions persist across reconnects.** Skills don't tear down on a transient WS drop — only on full shutdown — so you don't need to re-subscribe when the user reloads the PWA mid-session. The registry lives on `AudioServer` (process lifetime).

**Unsubscribing**: automatic on skill `teardown()`. Don't track subscriptions yourself.

**From a device without the voice socket**: the same event can arrive over HTTP (`GET /events/<key>?data=<JSON>` with the server's event token, [protocol.md](../protocol.md#http-events)), for example from an app on the user's phone ([phone.md](phone.md)). Your handler can't tell the difference and doesn't need to; the log line carries `via=http`.

**Not for PTT or audio** — those are framework-owned fixed message types. `client_event` is for everything else.

**Pushing events back to the client** — use `await ctx.emit_server_event(key, data)`. Symmetric to `client_event`: same wire shape (`{type: server_event, event, data}`). No-op (with debug log) if no client is currently connected. Old clients that don't recognize `server_event` log-and-ignore on their side, so emit is safe to call without checking what the connected client supports — the worst case is the recipient drops the message.

```python
await self._ctx.emit_server_event(
    "my_skill.led_red", {"on": True, "blink_ms": 250},
)
```

## Taking over the mic — `InputClaim`

> ⚠️ **Planned — not yet shipped.** This is T1.4 Stage 2 work.
> `MicRouter` shipped in T1.3 (one handler: the voice provider), but the
> `InputClaim` side-effect type, the claim lifecycle (`ClaimHandle`,
> `on_claim_end`, `ClaimEndReason`), and the provider suspend/resume
> contract aren't wired yet. The `yield_policy=YieldPolicy.YIELD_ABOVE`
> in the sample reflects pre-pivot vocabulary and will likely be replaced
> by a channel/priority expression. See `triage.md` T1.4.

Some skills need mic PCM to go somewhere other than the voice provider: a voice-memo skill writes mic to a file, a calls skill pipes mic to a remote peer. Return an `InputClaim` side effect from a tool result.

```python
from huxley_sdk import InputClaim, YieldPolicy

async def handle(self, tool_name: str, args: dict) -> ToolResult:
    if tool_name == "record_memo":
        writer = AudioWriter(self._memo_dir / f"{now_iso()}.wav")
        return ToolResult(
            output='{"recording": true}',
            side_effect=InputClaim(
                on_mic_frame=writer.write,
                speaker_source=None,
                on_claim_end=writer.close,
                title="Nota de voz",
            ),
        )
```

**While the claim is active**:

- Mic PCM frames go to your `on_mic_frame` handler, not the voice provider
- The voice provider session is suspended (resumes automatically when the claim ends)
- Optional `speaker_source` async iterator streams bytes to the client speaker (bidirectional I/O for calls)
- The claim runs on `Channel.COMMS` (priority 150). Content on CONTENT (audiobooks, radio) parks as `BACKGROUND/MUST_PAUSE` under patience and auto-resumes when the claim ends — no user command needed
- Single-slot policy: a second concurrent `start_input_claim` or side-effect `InputClaim` raises `ClaimBusyError`. Catch it and reject the peer cleanly (see `huxley-skill-telegram` for the reference)

**Claim `title`**: human-readable label for the claim, surfaced to UI-capable clients via the `claim_started` wire message. Set it to the contact name on a call, the file name on a voice memo, whatever is meaningful to show while the claim is active. Audio clients ignore it; the orb on huxley-web uses it as the status label ("Hablando con Mario"). Leave `None` for anonymous claims.

**The claim ends when**:

- Your `speaker_source` iterator exhausts
- The user PTTs (escape hatch — always available)
- Your skill cancels via the returned handle
- An `inject_turn(priority=InjectPriority.PREEMPT)` fires — PREEMPT unconditionally preempts COMMS. `NORMAL` and `BLOCK_BEHIND_COMMS` both queue behind an active claim and drain after it ends

In every case, your `on_claim_end(reason)` callback fires so you can clean up (flush files, close sockets, hang up calls).

**Preemption tiers** — see [the inject_turn priority guide](#priority-optional-priority). `PREEMPT` is the escape hatch for genuinely top-severity events (fire alarm, evacuation); `NORMAL` and `BLOCK_BEHIND_COMMS` both respect a live claim. Most urgent-reminder skills want `BLOCK_BEHIND_COMMS`, not `PREEMPT`.

## Logging — make your skill debuggable

Skills get a logger via the SDK context. Use it. The framework's debugging workflow (described in [`../observability.md`](../observability.md)) depends on every component emitting structured events with the right namespace.

```python
async def handle(self, tool_name: str, args: dict) -> ToolResult:
    await self.log.info("audiobooks.dispatch", tool=tool_name, args_keys=list(args))
    result = await self._do_the_thing(args)
    await self.log.info("audiobooks.result", success=result.success)
    return result
```

The convention: `<skill_name>.<event>`. The framework auto-injects the `turn` ID, so you don't have to thread it through.

## Testing

Skills must have unit tests. Mock the infrastructure (`Storage`, any external clients), assert on `ToolResult.output` and — for side-effect tools — check `isinstance(result.side_effect, AudioStream)` and invoke `result.side_effect.factory()` to verify the underlying stream call.

For end-to-end coverage of how your skill behaves inside the framework (factory latching, mid-chain interrupts, follow-up rounds), see the integration test pattern in [`test_coordinator_skill_integration.py`](../../server/runtime/tests/unit/test_coordinator_skill_integration.py) — it wires a real `TurnCoordinator` to a real skill with a mocked infrastructure.

Integration tests that hit real subprocess (ffmpeg) or real provider APIs live in `server/runtime/tests/integration/` and are marked `@pytest.mark.integration`. Skipped by default.

## Distribution — making your skill installable

Built-in skills (audiobooks, news, radio, reminders, rides, spotify, system, telegram, timers, whatsapp) live in `server/skills/<name>/` in this repo. Community skills are independent Python packages published on PyPI under the convention `huxley-skill-<name>`.

Skill-specific docs:

- [`audiobooks.md`](audiobooks.md) — long-form spoken audio playback with bookmark resume.
- [`telegram.md`](telegram.md) — full-duplex p2p Telegram voice calls AND text messages over a single Pyrogram userbot session. Outbound `call_contact` + `send_message`; inbound calls auto-answered, inbound messages debounced + coalesced into proactive announcements.
- [`whatsapp.md`](whatsapp.md): WhatsApp messages both ways and voice notes, through a local service. Takes Telegram's place in a persona; everything unheard is one announcement.
- [`rides.md`](rides.md): order a ride by voice from the watch, on a plain yes, with the trip told as it goes (Uber's web page, the person's own account).
- [`news.md`](news.md) — Open-Meteo weather + Google News RSS summarization.
- [`radio.md`](radio.md) — HTTP/Icecast streams via ffmpeg.
- [`spotify.md`](spotify.md) — Spotify through Spotify Soloist, streamed like radio.
- [`search.md`](search.md): open-web search (ddgs metasearch, Google News headlines, page excerpts; no API key) for anything that may have changed since the model's training.
- [`timers.md`](timers.md) — one-shot relative reminders ("recuérdame en 5 minutos") via proactive speech, persisted across restart.
- [`reminders.md`](reminders.md) — scheduled reminders for specific times ("recuérdame mañana a las 8") with kind-aware retry escalation, daily/weekly recurrence, and missed-reminder catch-up.

A persona enables a skill by listing it in `persona.yaml`:

```yaml
skills:
  - my_skill: { config_key: value }
```

The framework matches the YAML key (`my_skill`) to the package name (`huxley-skill-my_skill`) and instantiates it with the config dict.

## File layout for a new skill (post-SDK-extraction)

```
huxley-skill-my-thing/
├── pyproject.toml            # depends on huxley-sdk
├── README.md                 # what it does, config, examples
├── src/
│   └── huxley_skill_my_thing/
│       ├── __init__.py       # exports MySkill class
│       └── skill.py
└── tests/
    └── test_my_skill.py
```

The two first-party skills (`audiobooks`, `system`) live under `server/skills/<name>/` and are loaded via `huxley.skills` entry points exactly like a third-party skill would be. Their layout is the canonical reference for the structure above.
