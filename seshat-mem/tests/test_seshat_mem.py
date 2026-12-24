#!/usr/bin/env python3
"""Tests for seshat-mem (stdlib only: unittest, sqlite3, subprocess).

Run:  python3 -m unittest discover -s tests -v
"""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "seshat_mem.py"


def ts_ms(y, m, d, hh=10, mm=0, ss=0):
    import datetime
    return int(datetime.datetime(y, m, d, hh, mm, ss).timestamp() * 1000)


class SeshatMemTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "opencode.db")
        self.idx_dir = os.path.join(self.tmp.name, "idx")
        self._make_open()

    def _make_open(self):
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            CREATE TABLE session_v2 (id TEXT PRIMARY KEY, title TEXT);
            CREATE TABLE session_message (
              id TEXT PRIMARY KEY, session_id TEXT, type TEXT,
              time_created INTEGER, time_updated INTEGER, data TEXT);
            CREATE TABLE session_part (
              session_id TEXT, message_id TEXT, ordinal INTEGER, type TEXT,
              time_created INTEGER, time_updated INTEGER, data TEXT);
            """
        )
        t = ts_ms(2026, 12, 1, 10, 0)
        con.executemany("INSERT INTO session_v2 VALUES (?,?)", [
            ("s1", "Cat DB decision"),
            ("s2", "Docker build notes"),
        ])
        con.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?)", [
            ("m1", "s1", "user", t, t, json.dumps({"text":
                "Why did we pick SQLite over Postgres for the cat database?"})),
            ("m2", "s1", "user", t + 1000, t + 1000, json.dumps({"text":
                "my key is sk-abcdefghijklmnopqrstuvwx1234567890 keep it secret please"})),
            ("m3", "s1", "user", t + 2000, t + 2000, json.dumps({"text": "ok"})),
            ("m4", "s2", "user", t + 3000, t + 3000, json.dumps({"text":
                "Should the Docker image copy the prebuilt static assets?"})),
        ])
        con.executemany("INSERT INTO session_part VALUES (?,?,?,?,?,?,?)", [
            ("s1", "a1", 0, "text", t + 500, t + 500, json.dumps({"text":
                "We picked SQLite because it ships with Python and needs zero external dependencies."})),
            ("s1", "a2", 1, "tool", t + 600, t + 600, json.dumps({"text": "tool output ignored"})),
            ("s2", "a3", 0, "text", t + 3500, t + 3500, json.dumps({"parts": [
                {"text": "Docker layers get cached"},
                {"text": "Use a multi-stage build for the final image."}]})),
        ])
        con.commit()
        con.close()

    def run_cli(self, *args, db=None, home=None):
        env = dict(os.environ)
        env["SESHAT_MEM_DB"] = db if db is not None else self.db_path
        env["SESHAT_MEM_HOME"] = home if home is not None else self.idx_dir
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=env, capture_output=True, text=True, timeout=60,
        )

    def test_version(self):
        r = self.run_cli("--version")
        self.assertEqual(r.returncode, 0)
        self.assertIn("seshat-mem 1.0.0", r.stdout)

    def test_index_full_and_stats(self):
        r = self.run_cli("index", "--full")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("INDEX new=", r.stdout)
        # 4 long-enough fragments: m1, m2, m4, a1, a3 -> 5 (m3 too short, tool part skipped)
        self.assertIn("total=5", r.stdout)
        r = self.run_cli("stats")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STATS sessions=2 frags=5", r.stdout)
        self.assertIn("user=3 assistant=2", r.stdout)

    def test_search_json(self):
        self.run_cli("index", "--full")
        r = self.run_cli("search", "sqlite", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertGreaterEqual(len(data), 2)
        titles = {d["title"] for d in data}
        self.assertIn("Cat DB decision", titles)

    def test_search_text_and_filters(self):
        self.run_cli("index", "--full")
        r = self.run_cli("search", "sqlite", "--kind", "user")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RESULTS n=", r.stdout)
        self.assertNotIn("assistant", r.stdout.split("\n")[1])
        r = self.run_cli("search", "docker", "--since", "2030-01-01")
        self.assertIn("RESULTS n=0", r.stdout)
        r = self.run_cli("search", "docker", "--since", "2000-01-01")
        self.assertIn("RESULTS n=", r.stdout)
        self.assertNotIn("n=0", r.stdout)

    def test_redaction(self):
        self.run_cli("index", "--full")
        con = sqlite3.connect(os.path.join(self.idx_dir, "index.db"))
        rows = con.execute("SELECT body FROM frag").fetchall()
        con.close()
        joined = "\n".join(r[0] for r in rows)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwx1234567890", joined)
        self.assertIn("<redacted>", joined)

    def test_no_redact_flag(self):
        self.run_cli("index", "--full", "--no-redact")
        con = sqlite3.connect(os.path.join(self.idx_dir, "index.db"))
        joined = "\n".join(r[0] for r in con.execute("SELECT body FROM frag"))
        con.close()
        self.assertIn("sk-abcdefghijklmnopqrstuvwx1234567890", joined)

    def test_incremental_is_idempotent(self):
        self.run_cli("index", "--full")
        r = self.run_cli("index")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("new=0", r.stdout)
        self.assertIn("total=5", r.stdout)

    def test_show_and_timeline(self):
        self.run_cli("index", "--full")
        r = self.run_cli("search", "sqlite", "--json", "--limit", "50")
        ids = [d["id"] for d in json.loads(r.stdout)]
        self.assertTrue(ids)
        fid = ids[0]
        r = self.run_cli("show", str(fid))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip())
        r = self.run_cli("timeline", str(fid))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("\t", r.stdout)

    def test_missing_id(self):
        self.run_cli("index", "--full")
        r = self.run_cli("show", "999999")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no fragment", r.stderr)

    def test_query_injection_safely_ignored(self):
        self.run_cli("index", "--full")
        r = self.run_cli("search", 'foo" OR 1=1 --')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("RESULTS n=0", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_db(self):
        r = self.run_cli("index", db=os.path.join(self.tmp.name, "nope.db"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("not found", r.stderr)

    def test_index_permissions(self):
        self.run_cli("index", "--full")
        dmode = stat.S_IMODE(os.stat(self.idx_dir).st_mode)
        fmode = stat.S_IMODE(os.stat(os.path.join(self.idx_dir, "index.db")).st_mode)
        self.assertEqual(dmode, 0o700)
        self.assertEqual(fmode, 0o600)

    def test_usage_error_exit(self):
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
