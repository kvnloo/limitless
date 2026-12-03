"""push_reach while the send-only Telegram relay is selected (config push_telegram_chat_id): kevin-push ignores the
Hermes profile then, so a missing legacy profile must not be worded on the card, limitless_status or the
card_view state lines; an unready relay and failed sends still are, and profile mode is unchanged.

Synthetic state (tests/fixtures/state), synthetic Hermes homes with no sender profile, synthetic kevin-push logs,
a synthetic chat id and a made-up token file that is only ever lstat'ed. Nothing is run or sent."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import card, card_view, push_reach, tools  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402
from test_push_reach_card import (Base, DELIVERED_LAST, FAILING_LAST, NOW, PREFIX, SEND_FAILING,  # noqa: E402
                                  SENDER_MISSING, TODAY, write_log)

CHAT = 1234                                  # synthetic
RELAY_UNSET = PREFIX + ": the send-only relay is not set up"


class Relay(Base):
    """The sender profile is absent from the Hermes home in every test (Base never creates it)."""

    def setUp(self):
        super().setUp()
        self.token = Path(self.env["HOME"]) / ".local/state/kevin-push/bot-token"
        self.token.parent.mkdir(parents=True)
        self.token.write_text("made-up\n")
        self.token.chmod(0o600)
        self.relay_cfg({"push_profile": "sender-a", "push_log": "push-log.jsonl", "push_telegram_chat_id": CHAT})

    def relay_cfg(self, cfg):
        self.conf = cfg
        self.cfg.write_text(json.dumps(cfg))

    def reason(self):
        return push_reach.reason(self.conf, self.st, TODAY, self.env)

    def status(self):
        return tools.status_with_delivery(StateReader(self.st), NOW, self.conf, self.env, TODAY)["delivery"]

    def lines(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return card_view.state_lines(StateReader(self.st), NOW, TODAY, self.env)[0]

    def assert_everywhere(self, words):
        """The same words (or no line) on push_reach, limitless_status, card.build and card_view.state_lines."""
        self.assertEqual(push_reach.line(self.reason()), words)
        self.assertEqual(self.status()["value"], words)
        built = self.build()
        self.assertEqual(built["items"]["delivery"]["value"], words)
        for lines in (built["lines"], self.lines()):
            said = [ln for ln in lines if ln.startswith(PREFIX)]
            self.assertEqual(said, [words] if words else [], lines)

    # ready relay + missing legacy profile -------------------------------------------------------------------
    def test_a_ready_relay_with_no_legacy_profile_says_nothing(self):
        write_log(self.log, DELIVERED_LAST)
        self.assert_everywhere(None)

    def test_a_ready_relay_with_no_push_log_says_nothing(self):
        self.assert_everywhere(None)

    def test_no_profile_reply_hint_while_the_relay_is_on(self):
        write_log(self.log, FAILING_LAST)    # an open outage: in profile mode the card asks for a reply
        self.assertIsNone(push_reach.hint(self.conf, self.st, self.env))
        self.assertNotIn("Reply", " ".join(self.build()["lines"]))

    # unready relay ------------------------------------------------------------------------------------------
    def test_no_token_file_is_worded(self):
        self.token.unlink()
        write_log(self.log, DELIVERED_LAST)
        self.assert_everywhere(RELAY_UNSET)

    def test_a_permissive_token_file_is_worded(self):
        self.token.chmod(0o644)
        self.assert_everywhere(RELAY_UNSET)

    def test_a_chat_id_that_is_not_a_number_is_worded(self):
        self.relay_cfg(dict(self.conf, push_telegram_chat_id=str(CHAT)))
        self.assert_everywhere(RELAY_UNSET)

    def test_an_unready_relay_wins_over_failed_sends(self):
        self.token.unlink()
        write_log(self.log, FAILING_LAST)
        self.assert_everywhere(RELAY_UNSET)

    def test_the_card_cache_sees_the_token_change(self):
        write_log(self.log, DELIVERED_LAST)
        before = push_reach.key(self.conf, self.st, self.env)
        self.token.chmod(0o644)
        self.assertNotEqual(push_reach.key(self.conf, self.st, self.env), before)
        self.assertNotEqual(push_reach.key({k: v for k, v in self.conf.items() if k != "push_telegram_chat_id"},
                                           self.st, self.env), push_reach.key(self.conf, self.st, self.env))

    # failed sends -------------------------------------------------------------------------------------------
    def test_failed_relay_sends_are_still_worded(self):
        write_log(self.log, FAILING_LAST)
        self.assert_everywhere(SEND_FAILING)

    # profile mode unchanged ---------------------------------------------------------------------------------
    def test_without_the_key_a_missing_profile_is_still_worded(self):
        self.relay_cfg({k: v for k, v in self.conf.items() if k != "push_telegram_chat_id"})
        write_log(self.log, DELIVERED_LAST)
        self.assert_everywhere(SENDER_MISSING)

    def test_without_the_key_a_live_profile_and_failed_sends_are_as_before(self):
        self.relay_cfg({k: v for k, v in self.conf.items() if k != "push_telegram_chat_id"})
        self.sender()
        write_log(self.log, FAILING_LAST)
        self.assertEqual(push_reach.line(self.reason()), SEND_FAILING)
        self.sender()
        write_log(self.log, DELIVERED_LAST)
        self.assertIsNone(self.reason())

    def test_the_words_hold_no_digit_or_path(self):
        for leak in (str(CHAT), "/", "token", "sender-a"):
            self.assertNotIn(leak, RELAY_UNSET)
        self.assertFalse(any(c.isdigit() for c in RELAY_UNSET))


if __name__ == "__main__":
    unittest.main()
