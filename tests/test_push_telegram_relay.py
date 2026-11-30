"""The opt-in send-only Telegram relay (limitless/push_telegram_relay.py) through the real bin/kevin-push entry
point, with a stub at the HTTP boundary (urllib's OpenerDirector.open): nothing reaches Telegram, no hermes or
other process is started. Synthetic chat id and a made-up token only."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import contextlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from limitless import doctor, push_telegram_relay as relay  # noqa: E402

CHAT = 1234                      # synthetic
TOKEN = "123:fake_test_token"   # made up; must never appear in a log row or on stdout
OK = b'{"ok":true,"result":{"message_id":42,"chat":{"id":1234}}}'


class Relay(unittest.TestCase):
    def ctx(self, manager):
        value = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return value

    def setUp(self):
        self.home = Path(self.ctx(tempfile.TemporaryDirectory()))
        state = self.home / "state"
        state.mkdir()
        self.cfg = {"state": str(state), "push_telegram_chat_id": CHAT}
        self.config = self.home / "config.json"
        self.write_cfg(self.cfg)
        self.env = {"HOME": str(self.home), "LIMITLESS_CONFIG": str(self.config),
                    "CIRCADIAN_CLASS": "decision", "KEVIN_PUSH_STRICT": "1"}
        self.ctx(patch.dict(os.environ, self.env, clear=True))
        self.ctx(patch("pathlib.Path.home", return_value=self.home))
        self.token = self.home / ".local/state/kevin-push/bot-token"
        self.token.parent.mkdir(parents=True)
        self.token.write_text(TOKEN + "\n")
        self.token.chmod(0o600)
        self.open = self.ctx(patch("urllib.request.OpenerDirector.open"))
        self.open.return_value.__enter__.return_value.read.return_value = OK
        self.proc = self.ctx(patch("subprocess.run", side_effect=AssertionError("no process may start")))
        self.load()

    def write_cfg(self, cfg):
        self.config.write_text(json.dumps(cfg))

    def load(self):
        self.push = runpy.run_path(str(ROOT / "bin/kevin-push"))
        self.ctx(patch.dict(self.push["main"].__globals__, {   # never quiet, whatever the host says
            "q": type("Quiet", (), {"check": staticmethod(lambda *_: False)})}))

    def push_once(self, *extra, title="Relay test"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = self.push["main"](["kevin-push", *extra, "test", title, "Hello from the sender"])
        rows = (self.token.parent / "log.jsonl").read_text()
        self.assertNotIn(TOKEN, rows + out.getvalue())
        return rc, json.loads(rows.splitlines()[-1])

    def sent(self):
        return json.loads((self.token.parent / "sent.json").read_text())

    def test_success_is_one_send_message_post_and_records_receipt(self):
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"], row["message_id"]), (0, "telegram", 42))
        self.open.assert_called_once()
        req = self.open.call_args.args[0]
        self.assertEqual(req.full_url, f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        self.assertEqual(req.get_method(), "POST")
        data = json.loads(req.data)
        self.assertEqual(data["chat_id"], CHAT)
        self.assertTrue(data["text"].startswith("Relay test\n\nHello from the sender"))
        self.assertEqual([r.get("pending") for r in self.sent()], [None])   # settled as a real send

    def test_profile_and_target_overrides_are_ignored(self):
        os.environ.update(KEVIN_PUSH_PROFILE="someone", KEVIN_PUSH_TO="telegram:elsewhere")
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (0, "telegram"))
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["chat_id"], CHAT)

    def test_http_failure_does_not_settle_or_retry(self):
        self.open.side_effect = HTTPError("https://redacted", 403, "denied", Message(), io.BytesIO(b""))
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (3, "log (telegram rc=1)"))
        self.assertNotIn("message_id", row)
        self.open.assert_called_once()
        self.assertEqual(self.sent(), [])

    def test_wrong_chat_in_reply_is_a_failed_send(self):
        self.open.return_value.__enter__.return_value.read.return_value = \
            b'{"ok":true,"result":{"message_id":42,"chat":{"id":999}}}'
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (3, "log (telegram rc=1)"))
        self.assertEqual(self.sent(), [])

    def test_permissive_token_fails_closed(self):
        self.token.chmod(0o644)
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (3, "log (telegram rc=1)"))
        self.open.assert_not_called()

    def test_symlinked_token_fails_closed(self):
        real = self.home / "elsewhere"
        self.token.rename(real)
        self.token.symlink_to(real)
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (3, "log (telegram rc=1)"))
        self.open.assert_not_called()

    def test_reports_never_call_the_relay(self):
        os.environ["CIRCADIAN_CLASS"] = "report"
        rc, row = self.push_once()
        self.assertEqual((rc, row["how"]), (3, "log"))
        self.open.assert_not_called()

    def test_once_key_still_dedupes(self):
        self.assertEqual(self.push_once("--once", "k1")[0], 0)
        rc, row = self.push_once("--once", "k1", title="Relay test again")
        self.assertEqual(rc, 3)
        self.assertTrue(row["how"].startswith("log ("), row["how"])
        self.open.assert_called_once()

    def test_without_the_key_the_profile_route_is_unchanged(self):
        self.write_cfg({"state": self.cfg["state"]})
        self.load()
        with self.assertRaises(AssertionError):   # the normal route starts hermes; the stub refuses it
            self.push_once()
        self.proc.assert_called_once()
        self.assertEqual(self.proc.call_args.args[0][0], "hermes")
        self.open.assert_not_called()


class Doctor(unittest.TestCase):
    """The doctor's push sender row for the relay: files only (lstat), the token is never opened."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"HOME": self.tmp.name}
        self.token = Path(self.tmp.name) / ".local/state/kevin-push/bot-token"
        self.token.parent.mkdir(parents=True)
        self.token.write_text(TOKEN)
        self.token.chmod(0o600)

    def row(self, cfg):
        with patch("builtins.open", side_effect=AssertionError("the doctor opened a file")), \
                patch("os.open", side_effect=AssertionError("the doctor opened a file")):
            return doctor.push_sender_row(cfg, self.env)

    def test_ready(self):
        r = self.row({"push_telegram_chat_id": CHAT})
        self.assertEqual((r["status"], r["reason"]), ("live", relay.SET))

    def test_missing_token(self):
        self.token.unlink()
        r = self.row({"push_telegram_chat_id": CHAT})
        self.assertEqual(r["status"], "missing")
        self.assertIn("owner-only bot token file", r["reason"])
        self.assertFalse(r["reason"].startswith("missing"))

    def test_permissive_token(self):
        self.token.chmod(0o640)
        self.assertEqual(self.row({"push_telegram_chat_id": CHAT})["status"], "missing")

    def test_bad_chat_ids(self):
        for bad in ("1234", True, 0, -100123, 1.5, None):
            r = self.row({"push_telegram_chat_id": bad})
            self.assertEqual(r["status"], "missing", bad)
            self.assertIn("private numeric chat id", r["reason"])

    def test_no_key_falls_back_to_the_profile_row(self):
        r = doctor.push_sender_row({}, self.env, hermes_home=Path(self.tmp.name) / "nohome")
        self.assertNotIn("relay", r["reason"])

    def test_never_shows_the_chat_or_token(self):
        r = self.row({"push_telegram_chat_id": 987654321})
        self.assertNotIn("987654321", json.dumps(r))
        self.assertNotIn(TOKEN, json.dumps(r))


if __name__ == "__main__":
    unittest.main()
