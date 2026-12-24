#!/usr/bin/env python3
"""seshat-mem — a local, incremental FTS5 index of your OpenCode session history.

Zero dependencies (Python stdlib only), zero LLM calls, zero daemon.
Source (read-only): ~/.local/share/opencode/opencode.db  (OpenCode V2: session_message / session_part)
Index:              ~/.local/share/seshat-mem/index.db   (directory 0700, file 0600)

Environment overrides (optional):
  SESHAT_MEM_DB    path to opencode.db
  SESHAT_MEM_HOME  directory for the index (index.db lives inside)
"""

import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
import time

__version__ = "1.0.0"

DB_PATH = os.environ.get("SESHAT_MEM_DB") or os.path.expanduser(
    "~/.local/share/opencode/opencode.db"
)
IDX_DIR = os.environ.get("SESHAT_MEM_HOME") or os.path.expanduser(
    "~/.local/share/seshat-mem"
)
IDX = os.path.join(IDX_DIR, "index.db")

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS frag (
  id INTEGER PRIMARY KEY,
  src_key TEXT NOT NULL UNIQUE,
  sid TEXT NOT NULL,
  kind TEXT NOT NULL,
  ts INTEGER NOT NULL,
  title TEXT,
  body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_frag_ts ON frag(ts);
CREATE INDEX IF NOT EXISTS idx_frag_sid ON frag(sid, ts);
CREATE VIRTUAL TABLE IF NOT EXISTS frag_fts USING fts5(
  body, content='frag', content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);
CREATE TRIGGER IF NOT EXISTS frag_ai AFTER INSERT ON frag BEGIN
  INSERT INTO frag_fts(rowid, body) VALUES (new.id, new.body);
END;
CREATE TRIGGER IF NOT EXISTS frag_ad AFTER DELETE ON frag BEGIN
  INSERT INTO frag_fts(frag_fts, rowid, body) VALUES('delete', old.id, old.body);
END;
CREATE TRIGGER IF NOT EXISTS frag_au AFTER UPDATE ON frag BEGIN
  INSERT INTO frag_fts(frag_fts, rowid, body) VALUES('delete', old.id, old.body);
  INSERT INTO frag_fts(rowid, body) VALUES (new.id, new.body);
END;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""

# Common secret shapes are replaced with "<redacted>" before anything is written
# to the index. This is a safety net, not a guarantee: the index still contains
# your session text, so treat it with the same care as your OpenCode history.
SECRET_PATTERNS = [re.compile(p) for p in (
    r"sk-[A-Za-z0-9]{20,}",
    r"AIza[0-9A-Za-z_\-]{30,}",
    r"AQ\.[A-Za-z0-9_\-]{20,}",
    r"ghp_[A-Za-z0-9]{30,}",
    r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    r"eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
)]


def die(msg, code=2):
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def fmt_ts(ms):
    return datetime.datetime.fromtimestamp(ms / 1000.0).strftime("%Y-%m-%d %H:%M")


def one_line(text, limit):
    return re.sub(r"\s+", " ", text or "").strip()[:limit]


def redact(text):
    for pat in SECRET_PATTERNS:
        text = pat.sub("<redacted>", text)
    return text


def extract_text(data):
    """Pull plain text out of a row JSON (session_part / session_message)."""
    try:
        obj = json.loads(data)
    except (ValueError, TypeError):
        return ""
    if not isinstance(obj, dict):
        return ""
    text = obj.get("text")
    if isinstance(text, str):
        return text.strip()
    parts = obj.get("parts")
    if isinstance(parts, list):
        chunks = [p.get("text", "") for p in parts
                  if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "\n".join(chunks).strip()
    return ""


def open_source():
    if not os.path.exists(DB_PATH):
        die("ERROR: opencode.db not found at %s (set SESHAT_MEM_DB to override)" % DB_PATH)
    last = None
    for attempt in range(3):
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True, timeout=5)
            conn.execute("SELECT 1 FROM session_v2 LIMIT 1")
            return conn
        except sqlite3.OperationalError as exc:
            last = exc
            if "locked" in str(exc).lower() and attempt < 2:
                time.sleep(0.5)
                continue
            break
    if last is not None and "locked" in str(last).lower():
        die("ERROR: database is locked (try again in a few seconds)")
    die("ERROR: cannot read OpenCode V2 database (%s); "
        "seshat-mem needs tables session_v2 / session_part / session_message" % last)


def open_index():
    os.umask(0o077)
    if not os.path.isdir(IDX_DIR):
        os.makedirs(IDX_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(IDX_DIR, 0o700)
    except OSError:
        pass
    conn = sqlite3.connect(IDX, timeout=5)
    conn.executescript(SCHEMA)
    conn.commit()
    try:
        os.chmod(IDX, 0o600)
    except OSError:
        pass
    return conn


def refresh(full=False, redact_text=True, quiet=False):
    src = open_source()
    idx = open_index()

    prev_wm = 0
    if full:
        idx.execute("DELETE FROM frag")
        idx.execute("INSERT INTO frag_fts(frag_fts) VALUES('rebuild')")
        idx.execute("DELETE FROM meta WHERE k='wm'")
        idx.commit()
        since = 0
    else:
        row = idx.execute("SELECT v FROM meta WHERE k='wm'").fetchone()
        prev_wm = int(row[0]) if row else 0
        # re-read the last 2 minutes to catch rows still being written
        since = max(0, prev_wm - 120000) if prev_wm else 0

    titles = dict(src.execute("SELECT id, title FROM session_v2"))
    existing = set(r[0] for r in idx.execute("SELECT src_key FROM frag"))

    rows = []
    for sid, mid, ordinal, _tc, tu, data in src.execute(
        "SELECT p.session_id, p.message_id, p.ordinal, p.time_created, p.time_updated, p.data "
        "FROM session_part p WHERE p.type='text' AND p.time_updated > ?", (since,)):
        rows.append(("p:%s:%s" % (mid, ordinal), sid, "assistant", tu, titles.get(sid), data))
    for mid, sid, _tc, tu, data in src.execute(
        "SELECT m.id, m.session_id, m.time_created, m.time_updated, m.data "
        "FROM session_message m WHERE m.type='user' AND m.time_updated > ?", (since,)):
        rows.append(("m:%s" % mid, sid, "user", tu, titles.get(sid), data))

    new = updated = 0
    max_ts = 0
    for key, sid, kind, ts, title, data in rows:
        if ts > max_ts:
            max_ts = ts
        body = extract_text(data)
        if len(body) < 25:
            continue
        if redact_text:
            body = redact(body)
            title = redact(title) if isinstance(title, str) else title
        idx.execute(
            "INSERT INTO frag(src_key, sid, kind, ts, title, body) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(src_key) DO UPDATE SET body=excluded.body, ts=excluded.ts, title=excluded.title",
            (key, sid, kind, ts, title, body))
        if key in existing:
            updated += 1
        else:
            new += 1
    wm = max(prev_wm, max_ts)
    idx.execute("INSERT INTO meta(k, v) VALUES('wm', ?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (str(wm),))
    idx.commit()
    total = idx.execute("SELECT count(*) FROM frag").fetchone()[0]
    src.close()
    idx.close()
    if not quiet:
        print("INDEX new=%d updated=%d total=%d wm=%d" % (new, updated, total, wm))
    return new, updated, total, wm


def sanitize_query(query):
    """Turn free text into a safe FTS5 AND-query of quoted tokens."""
    tokens = []
    for token in query.split():
        for ch in "\"'():*^-":
            token = token.replace(ch, "")
        if token:
            tokens.append(token)
    return " AND ".join('"%s"' % t.replace('"', '""') for t in tokens)


def cmd_index(args):
    refresh(full=args.full, redact_text=not args.no_redact, quiet=False)
    return 0


def cmd_search(args):
    if not args.no_refresh:
        refresh(quiet=True)
    fts = sanitize_query(args.query)
    if not fts:
        print("RESULTS n=0 shown=0")
        return 0
    idx = open_index()
    sql = ("SELECT f.id, f.ts, f.kind, f.title, snippet(frag_fts, 0, '', '', '…', 14) "
           "FROM frag_fts JOIN frag f ON f.id = frag_fts.rowid WHERE frag_fts MATCH ?")
    params = [fts]
    if args.kind:
        sql += " AND f.kind = ?"
        params.append(args.kind)
    if args.since:
        since_ms = int(datetime.datetime.strptime(args.since, "%Y-%m-%d").timestamp() * 1000)
        sql += " AND f.ts >= ?"
        params.append(since_ms)
    sql += " ORDER BY f.ts DESC LIMIT 200"
    rows = idx.execute(sql, params).fetchall()
    idx.close()

    total = len(rows)
    shown = min(args.limit, total)
    if args.json:
        print(json.dumps([{
            "id": r[0], "ts": r[1], "kind": r[2],
            "title": r[3] or "", "snippet": one_line(r[4], 200),
        } for r in rows[:shown]], ensure_ascii=False))
        return 0
    print("RESULTS n=%d shown=%d (use: seshat-mem show <id> | seshat-mem timeline <id>)"
          % (total, shown))
    for rid, ts, kind, title, snippet in rows[:shown]:
        print("%d\t%s\t%s\t%s\t%s" % (rid, fmt_ts(ts), kind,
                                      one_line(title, 40), one_line(snippet, 100)))
    return 0


def cmd_timeline(args):
    idx = open_index()
    row = idx.execute("SELECT sid, ts FROM frag WHERE id = ?", (args.id,)).fetchone()
    if row is None:
        idx.close()
        die("ERROR: no fragment with id %s" % args.id)
    sid, ts = row
    window = idx.execute(
        "SELECT id, ts, kind, body FROM frag WHERE sid = ? AND ts BETWEEN ? AND ? ORDER BY ts",
        (sid, ts - 3600000, ts + 3600000)).fetchall()
    # +/- args.window fragments around the hit within the same session
    pos = [i for i, r in enumerate(window) if r[0] == args.id]
    lo = max(0, (pos[0] if pos else 0) - args.window)
    hi = min(len(window), (pos[0] if pos else 0) + args.window + 1)
    for rid, rts, kind, body in window[lo:hi]:
        print("%d\t%s\t%s\t%s" % (rid, fmt_ts(rts), kind, one_line(body, 100)))
    idx.close()
    return 0


def cmd_show(args):
    idx = open_index()
    row = idx.execute("SELECT body FROM frag WHERE id = ?", (args.id,)).fetchone()
    idx.close()
    if row is None:
        die("ERROR: no fragment with id %s" % args.id)
    body = row[0]
    if len(body) > 8000:
        body = body[:8000] + "…[truncated]"
    print(body)
    return 0


def cmd_stats(_args):
    idx = open_index()
    sessions = idx.execute("SELECT count(DISTINCT sid) FROM frag").fetchone()[0]
    frags = idx.execute("SELECT count(*) FROM frag").fetchone()[0]
    user = idx.execute("SELECT count(*) FROM frag WHERE kind='user'").fetchone()[0]
    assistant = idx.execute("SELECT count(*) FROM frag WHERE kind='assistant'").fetchone()[0]
    nbytes = idx.execute("SELECT coalesce(sum(length(body)), 0) FROM frag").fetchone()[0]
    idx.close()
    print("STATS sessions=%d frags=%d user=%d assistant=%d bytes=%d"
          % (sessions, frags, user, assistant, nbytes))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="seshat-mem",
        description="Local full-text search over your OpenCode session history "
                    "(FTS5, $0, no LLM, no daemon).",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_index = sub.add_parser("index", help="update the index incrementally")
    p_index.add_argument("--full", action="store_true",
                         help="rebuild the index from scratch")
    p_index.add_argument("--no-redact", action="store_true",
                         help="disable secret redaction (not recommended)")
    p_index.set_defaults(func=cmd_index)

    p_search = sub.add_parser("search", help="search the history (FTS5)")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--kind", choices=["user", "assistant"])
    p_search.add_argument("--since", metavar="YYYY-MM-DD")
    p_search.add_argument("--json", action="store_true")
    p_search.add_argument("--no-refresh", action="store_true")
    p_search.set_defaults(func=cmd_search)

    p_timeline = sub.add_parser("timeline",
                                help="show neighbouring fragments from the same session")
    p_timeline.add_argument("id", type=int)
    p_timeline.add_argument("--window", type=int, default=3)
    p_timeline.set_defaults(func=cmd_timeline)

    p_show = sub.add_parser("show", help="print the full text of a fragment")
    p_show.add_argument("id", type=int)
    p_show.set_defaults(func=cmd_show)

    p_stats = sub.add_parser("stats", help="index statistics")
    p_stats.set_defaults(func=cmd_stats)

    return parser


def main():
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except SystemExit:
        raise
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            die("ERROR: database is locked")
        die("ERROR: %s" % exc)
    except Exception as exc:  # no traceback in the user's face
        die("ERROR: %s" % exc)


if __name__ == "__main__":
    sys.exit(main())
