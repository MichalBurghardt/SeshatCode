# seshat-mem

**Local full-text search over your [OpenCode](https://opencode.ai) session history.**
SQLite FTS5 · Python stdlib only · zero LLM calls · zero daemon · $0.

> Ever asked yourself *"where did we decide that?"*, *"what was that model called?"* or
> *"which session was about the invoice parser?"* — `seshat-mem` answers in milliseconds,
> straight from your local `opencode.db`. Nothing leaves your machine.

## Why

OpenCode keeps every session in a local SQLite database (`~/.local/share/opencode/opencode.db`),
but the text lives inside JSON rows across a few tables — grepping it is awkward and slow.
`seshat-mem` builds a small **FTS5** index over the text parts and gives you a tiny CLI:

`search` → `timeline` → `show`

Incremental, resumable, and private. No API keys, no embeddings, no network.

## Requirements

- Python 3.8+ (stdlib only — `sqlite3` must include FTS5, which is the default in CPython builds)
- An OpenCode **V2** database (`session_v2`, `session_message`, `session_part`) at
  `~/.local/share/opencode/opencode.db` (override with `SESHAT_MEM_DB`)

## Install

```bash
git clone https://github.com/MichalBurghardt/SeshatCode.git
cd SeshatCode/seshat-mem
install -m 755 seshat_mem.py ~/.local/bin/seshat-mem
```

Or just run it in place: `python3 seshat_mem.py --help`.

## Quick start

```console
$ seshat-mem index --full
INDEX new=19912 updated=0 total=19912 wm=1798154199084

$ seshat-mem search "tinsel alpha" --limit 3
RESULTS n=4 shown=3 (use: seshat-mem show <id> | seshat-mem timeline <id>)
8707  2026-12-14 20:03  assistant  Repozytorium ecc dla systemu agentowego  …"Tinsel Alpha" # gdzie ustaliliśmy…
8705  2026-12-14 20:02  assistant  Repozytorium ecc dla systemu agentowego  …„Tinsel Alpha" → decyzja z 05.12…
7946  2026-12-05 13:05  assistant  Przydział modeli agentom SeshatCode      …Tinsel Alpha — odpada. Test:…
```

`index --full` took ~45 s for ~3,000 sessions / ~20,000 fragments on a laptop (CPU only).

## Commands

| command | what it does |
|---|---|
| `seshat-mem index [--full] [--no-redact]` | Update the index incrementally (or rebuild with `--full`). |
| `seshat-mem search <query> [--limit N] [--kind user\|assistant] [--since YYYY-MM-DD] [--json] [--no-refresh]` | FTS5 search. Default `--limit 8`, `--kind` filter, `--json` for scripts. Refreshes the index first unless `--no-refresh`. At most the 200 most recent matches are counted. |
| `seshat-mem timeline <id> [--window N]` | Neighbouring fragments from the same session around a hit (default ±3, within ±1 h). |
| `seshat-mem show <id>` | Print the full text of a fragment (truncated at 8,000 chars). |
| `seshat-mem stats` | Index statistics (sessions, fragments, user/assistant split, bytes). |

Search semantics: whitespace-separated tokens are **AND**-ed as FTS5 phrases; characters
`" ' ( ) : * ^ -` are stripped from each token, so arbitrary input (including SQL/FTS operators)
is safe.

Output timestamps are local time (`time_updated` of each fragment).

## Environment

| variable | default | meaning |
|---|---|---|
| `SESHAT_MEM_DB` | `~/.local/share/opencode/opencode.db` | OpenCode database (opened **read-only**). |
| `SESHAT_MEM_HOME` | `~/.local/share/seshat-mem` | Directory holding `index.db` (created `0700`, index `0600`). |

## How it works

- Reads `session_message` (`type='user'`) and `session_part` (`type='text'`, assistant text) from
  OpenCode's database in read-only mode.
- Splits nothing — the unit is the message/part; fragments shorter than 25 characters are skipped.
- Stores them in `frag(src_key UNIQUE, sid, kind, ts, title, body)` plus an external-content
  FTS5 table `frag_fts` kept in sync by triggers (`unicode61 remove_diacritics 2` → diacritic-insensitive,
  e.g. `zaleznosci` matches `zależności`).
- Incremental: a watermark (`meta.wm`) plus a 2-minute overlap re-reads rows still being written
  (`INSERT … ON CONFLICT DO UPDATE`), so running `search` while you chat is safe.
- The index lives next to OpenCode's data; `--full` rebuilds it from scratch.

## Privacy

- Everything stays local. No network, no telemetry.
- Common secret shapes are replaced with `<redacted>` before being written to the index
  (`sk-…`, `AIza…`, `AQ.…`, `ghp_…`, `xox?-…`, JWT-ish `eyJ…`, `-----BEGIN … PRIVATE KEY-----`).
  This is a safety net, not a guarantee — `--no-redact` disables it if you need the raw text.
- The index contains your session text: treat `index.db` with the same care as `opencode.db`
  (permissions `0700`/`0600` are enforced on creation).

## Compatibility

Built and tested against OpenCode V2 (2.6.x) schema: `session_v2`, `session_message`, `session_part`.
If a future OpenCode version changes the schema, `seshat-mem` fails with a clear message —
issues and PRs are welcome.

## Tests

```bash
cd seshat-mem
python3 -m unittest discover -s tests -v
```

13 tests — synthetic OpenCode V2 database, redaction, incremental idempotency, filters,
timeline/show, injection-safe queries, permissions, missing-DB handling.

## License

MIT — see the [LICENSE](../LICENSE) file.
