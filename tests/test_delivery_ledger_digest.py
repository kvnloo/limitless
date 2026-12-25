"""The digest in delivery_ledger: folded rows, their carrier, the window-end flush, the max hold age.

The design and the first five tests are murtazox04's (kvnloo/limitless#171). Synthetic targets only; nothing is
sent. NOW is an arbitrary epoch.
"""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from limitless import delivery_ledger as dl  # noqa: E402

NOW = 2_000_000_000.0
H = 3600.0
DAY = NOW - 6 * H
T = "telegram:synthetic-chat:"


class Digest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = dl.open_ledger(Path(tmp.name) / "ledger.sqlite3")
        self.addCleanup(self.db.close)

    def row(self, row_id):
        return dict(self.db.execute("SELECT * FROM delivery WHERE id = ?", (row_id,)).fetchone())

    def states(self, ids):
        return [self.row(i)["state"] for i in ids]

    def cap_hold(self, body, at, **kw):
        self.db.execute("INSERT INTO delivery (target, window_class, state, reason, body, created_at, release_after)"
                        " VALUES (?, 'anytime', 'held', 'cap', ?, ?, ?)", (T, body, at, kw.get("release_after")))
        return self.db.execute("SELECT last_insert_rowid()").fetchone()[0]

    def carrier(self, body="alert title", **kw):
        r = dl.reserve(self.db, T, body, day_start=DAY, now=NOW, fold=True, **kw)
        self.assertEqual(r.state, "queued")
        return r

    # --- murtazox04's five tests (#171)
    def test_1_a_failed_carrier_returns_its_folded_rows_to_held_with_their_reasons(self):
        ids = [self.cap_hold("a title", NOW - 3 * H), dl.reserve(self.db, T, "b title", day_start=DAY, now=NOW - 2 * H,
                                                                 hold="quiet", release_after=NOW - H).id]
        r = self.carrier()
        self.assertEqual(r.folded, tuple(ids))
        self.assertEqual(self.states(ids), ["folded", "folded"])
        self.assertEqual({self.row(i)["carrier_id"] for i in ids}, {r.id})
        dl.mark_failed(self.db, r.id)
        self.assertEqual(self.states(ids), ["held", "held"])
        self.assertEqual([self.row(i)["reason"] for i in ids], ["cap", "quiet"])
        self.assertEqual([self.row(i)["carrier_id"] for i in ids], [None, None])
        self.assertEqual((self.row(r.id)["state"], self.row(r.id)["reason"]), ("held", "failed"))

    def test_2_an_unknown_carrier_leaves_its_folded_rows_neither_released_nor_expired(self):
        ids = [self.cap_hold("a title", NOW - 3 * H, release_after=NOW - H)]
        r = self.carrier()
        dl.mark_unknown(self.db, r.id)
        self.assertEqual(dl.due_held(self.db, NOW + 365 * 24 * H), [])
        self.assertEqual(dl.expire_old(self.db, NOW + 365 * 24 * H), 0)
        self.assertEqual(self.states(ids), ["folded"])
        dl.mark_sent(self.db, r.id, NOW)   # delivered: one join, the rows themselves unchanged
        self.assertEqual(self.states(ids), ["folded"])
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM delivery f JOIN delivery c ON c.id = f.carrier_id"
            " WHERE f.state = 'folded' AND c.state = 'sent'").fetchone()[0], 1)

    def test_3_overflow_leaves_exactly_k_rows_held_and_the_line_says_k(self):
        ids = [self.cap_hold(f"title {i}", NOW - 5 * H + i) for i in range(9)]
        r = self.carrier("alert title")        # one carrier line: 5 free = count line + 3 rows + "+K more held"
        self.assertEqual(r.folded, tuple(ids[:3]))
        lines = r.text.splitlines()
        self.assertEqual(len(lines), dl.PUSH_LINES)
        self.assertEqual(lines[0], "alert title")
        self.assertEqual(lines[1], "3 held messages:")
        self.assertEqual(lines[2:5], ["title 0", "title 1", "title 2"])
        self.assertEqual(lines[-1], "+6 more held")
        self.assertEqual(self.states(ids[3:]), ["held"] * 6)
        self.assertEqual(self.states(ids[:3]), ["folded"] * 3)

    def test_4_the_tick_sends_a_digest_only_message_when_no_carrier_came(self):
        ids = [self.cap_hold(f"title {i}", NOW - 5 * H + i, release_after=NOW - H) for i in range(2)]
        out = dl.flush_held(self.db, T, day_start=DAY, now=NOW)
        self.assertEqual(out.folded, tuple(ids))
        self.assertEqual(out.text, "2 held messages:\ntitle 0\ntitle 1")
        self.assertEqual(dl.used(self.db, T, DAY), 1)           # one slot, like any message
        self.assertEqual(self.states(ids), ["folded", "folded"])
        self.assertIsNone(dl.flush_held(self.db, T, day_start=DAY, now=NOW + 60))   # a message just went out

    def test_4b_no_slot_means_everything_stays_held(self):
        ids = [self.cap_hold("title", NOW - H)]
        for i in range(dl.DEFAULT_CAP - 1):   # anytime may fill cap - 1 slots
            dl.reserve(self.db, T, f"m{i}", day_start=DAY, now=NOW - 2 * H)
        self.assertIsNone(dl.flush_held(self.db, T, day_start=DAY, now=NOW))
        self.assertEqual(self.states(ids), ["held"])

    def test_5_a_cap_hold_from_1400_survives_until_the_next_day_start(self):
        d0 = 1_999_900_000.0                     # 07:00 of day D
        d1 = d0 + 24 * H
        held = self.cap_hold("cap hold at 14:00", d0 + 7 * H)
        self.assertEqual(dl.expire_old(self.db, d0), 0)           # at d1 the previous day_start is d0
        self.assertEqual(self.row(held)["state"], "held")
        self.assertEqual(dl.release(self.db, held, day_start=d1, now=d1).state, "queued")   # a fresh budget
        late = self.cap_hold("cap hold at 14:00, never released", d0 + 7 * H)
        self.assertEqual(dl.expire_old(self.db, d1), 1)           # at d1 + 24 h the previous day_start is d1
        self.assertEqual(self.row(late)["state"], "expired")

    def test_5b_a_row_older_than_the_previous_day_start_expires(self):
        d1 = 1_999_900_000.0 + 24 * H
        old = self.cap_hold("old", d1 - 30 * H)
        new = self.cap_hold("new", d1 - 10 * H)
        self.assertEqual(dl.expire_old(self.db, d1 - 24 * H), 1)
        self.assertEqual((self.row(old)["state"], self.row(new)["state"]), ("expired", "held"))

    # --- the rest of the spec
    def test_a_folded_row_takes_no_slot_and_the_table_ties_state_to_carrier_id(self):
        self.cap_hold("t", NOW - H)
        r = self.carrier()
        self.assertEqual(dl.used(self.db, T, DAY), 1)
        self.assertIsNone(self.row(r.folded[0])["reserved_at"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE delivery SET carrier_id = ? WHERE id = ?", (r.id, r.id))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE delivery SET state = 'folded' WHERE id = ?", (r.id,))

    def test_nothing_folds_into_a_bypass_carrier(self):
        ids = [self.cap_hold("t", NOW - H)]
        r = dl.reserve(self.db, T, "failure alert", day_start=DAY, now=NOW, window_class="bypass", fold=True)
        self.assertEqual((r.folded, r.text), ((), "failure alert"))
        self.assertEqual(self.states(ids), ["held"])

    def test_fewer_than_two_free_lines_folds_nothing(self):
        ids = [self.cap_hold("t", NOW - H)]
        r = self.carrier("\n".join(f"line {i}" for i in range(5)))
        self.assertEqual((r.folded, r.text.count("\n")), ((), 4))
        self.assertEqual(self.states(ids), ["held"])

    def test_a_dedup_hold_is_never_folded_and_a_second_copy_of_a_held_message_is_a_dedup(self):
        first = dl.reserve(self.db, T, "title", day_start=DAY, now=NOW - 2 * H, hold="sleep", release_after=NOW - H, dedup_key="k:x")
        again = dl.reserve(self.db, T, "title", day_start=DAY, now=NOW - H, dedup_key="k:x")
        self.assertEqual((first.state, again.state, again.reason), ("held", "held", "dedup"))
        r = self.carrier()
        self.assertEqual(r.folded, (first.id,))
        self.assertEqual(self.row(again.id)["state"], "held")

    def test_a_repeat_of_a_folded_message_is_held_as_dedup(self):
        dl.reserve(self.db, T, "title", day_start=DAY, now=NOW - 2 * H, hold="sleep", release_after=NOW - H, dedup_key="k:x")
        self.carrier()
        again = dl.reserve(self.db, T, "title", day_start=DAY, now=NOW + 1, dedup_key="k:x")
        self.assertEqual((again.state, again.reason), ("held", "dedup"))

    def test_an_event_key_dedupes_forever_and_an_ordinary_key_for_the_budget_day(self):
        for key in ("once:wake_brief:synthetic", "k:ordinary"):
            r = dl.reserve(self.db, T, "x", day_start=DAY - 48 * H, now=NOW - 40 * H, dedup_key=key)
            dl.mark_sent(self.db, r.id, NOW - 40 * H)
        ev = dl.reserve(self.db, T, "x", day_start=DAY, now=NOW, dedup_key="once:wake_brief:synthetic")
        od = dl.reserve(self.db, T, "x", day_start=DAY, now=NOW, dedup_key="k:ordinary")
        self.assertEqual((ev.state, ev.reason), ("held", "dedup"))
        self.assertEqual(od.state, "queued")

    def test_wind_down_is_stored_as_anytime(self):
        r = dl.reserve(self.db, T, "x", day_start=DAY, now=NOW, window_class="wind_down")
        self.assertEqual(self.row(r.id)["window_class"], "anytime")

    def test_a_failed_digest_only_carrier_rests_in_failed_and_its_rows_are_held_again(self):
        ids = [self.cap_hold("t", NOW - H)]
        out = dl.flush_held(self.db, T, day_start=DAY, now=NOW)
        dl.mark_failed(self.db, out.id)
        self.assertEqual((self.row(out.id)["state"], self.row(out.id)["reserved_at"]), ("failed", None))
        self.assertEqual(self.states(ids), ["held"])
        self.assertEqual(dl.used(self.db, T, DAY), 0)
        again = dl.flush_held(self.db, T, day_start=DAY, now=NOW + dl.FLUSH_RETRY_S + 1)   # the failed row is not folded
        self.assertEqual(again.folded, tuple(ids))

    def test_two_ticks_inside_the_retry_delay_after_a_failure_make_one_digest_row(self):   # murtazox04, #211
        self.cap_hold("t", NOW - H)
        for now in (NOW, NOW + 1, NOW + 2):
            out = dl.flush_held(self.db, T, day_start=DAY, now=now)
            if out:
                dl.mark_failed(self.db, out.id)
        n = lambda: self.db.execute("SELECT COUNT(*) FROM delivery WHERE job_id = ?", (dl.DIGEST_JOB,)).fetchone()[0]
        self.assertEqual(n(), 1)
        self.assertIsNotNone(dl.flush_held(self.db, T, day_start=DAY, now=NOW + dl.FLUSH_RETRY_S + 1))
        self.assertEqual(n(), 2)

    def test_a_failed_message_with_no_release_after_is_tried_once_per_retry_delay_not_once_per_tick(self):   # murtazox04, #211
        row_id = dl.reserve(self.db, T, "x", day_start=DAY, now=NOW).id
        dl.mark_failed(self.db, row_id)
        attempts = [NOW]
        for now in (NOW + 2, NOW + 4, NOW + dl.FLUSH_RETRY_S - 1, NOW + dl.FLUSH_RETRY_S, NOW + dl.FLUSH_RETRY_S + 2):
            for r in dl.due_held(self.db, now):
                if dl.release(self.db, r["id"], day_start=DAY, now=now).state == "queued":
                    attempts.append(now)
                    dl.mark_failed(self.db, r["id"])
        self.assertEqual(attempts, [NOW, NOW + dl.FLUSH_RETRY_S])
        self.assertEqual(self.row(row_id)["release_after"], NOW + 2 * dl.FLUSH_RETRY_S)   # from the last attempt

    def test_a_failed_send_keeps_the_retry_time_the_caller_names(self):
        row_id = dl.reserve(self.db, T, "x", day_start=DAY, now=NOW).id
        dl.mark_failed(self.db, row_id, release_after=NOW + 7)
        self.assertEqual(self.row(row_id)["release_after"], NOW + 7)

    def test_a_quiet_or_sleep_hold_without_release_after_is_refused_and_a_cap_hold_is_due_at_once(self):
        for hold in dl.HOLD_REASONS:
            with self.assertRaises(ValueError):
                dl.reserve(self.db, T, "x", day_start=DAY, now=NOW, hold=hold)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM delivery").fetchone()[0], 0)
        cap_id = self.cap_hold("t", NOW - H)
        self.assertEqual([r["id"] for r in dl.due_held(self.db, NOW)], [cap_id])

    def test_folding_a_row_that_is_no_longer_held_raises(self):   # murtazox04, #211: also under python -O
        carrier = self.carrier()
        with self.assertRaises(RuntimeError):
            dl._fold(self.db, carrier.id, (carrier.id,))

    def test_a_rolled_back_fold_leaves_every_row_held(self):
        ids = [self.cap_hold("t", NOW - H)]
        with self.assertRaises(ValueError):
            dl.reserve(self.db, T, "x", day_start=NOW + 1, now=NOW, fold=True)
        self.assertEqual(self.states(ids), ["held"])


if __name__ == "__main__":
    unittest.main()
