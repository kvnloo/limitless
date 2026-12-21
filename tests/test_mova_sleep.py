"""Synthetic MOVA summaries through the registered sleep tool, never a real store."""
import hermetic_env  # noqa: F401
import json
import os
from datetime import timedelta
from unittest import mock

from test_sleep_tool import Base, FakeCtx, NOW, TODAY, local, plugin, wear


def session(ago):
    start = int(local(TODAY - timedelta(days=ago), 23))
    return {"startTs": start, "endTs": start + 8 * 3600, "avgHrv": 9876, "note": "private"}


class MovaSleep(Base):
    def setUp(self):
        super().setUp()
        self.path = self.st / "private.json"
        self.opts = {"mova_sleep_summary_file": self.path.name}
        self.rows = [session(i) for i in range(4, 0, -1)]

    def query(self, rows=None, **cfg):
        self.cfg.write_text(json.dumps(cfg))
        if rows is not None:
            self.path.write_text(json.dumps({"sessions": rows}))
        with mock.patch.dict(os.environ, self.env), mock.patch("time.time", return_value=NOW):
            ctx = FakeCtx()
            plugin.register(ctx)
            result = ctx.tools["limitless_sleep"]["handler"]({})
        self.assertNotRegex(result, r"private|9876|startTs|endTs|avgHrv|" + str(self.rows[0]["startTs"]))
        return json.loads(result)

    def test_opt_in_and_minimal_output(self):
        self.assertIsNone(self.query(self.rows)["value"])
        out = self.query(**self.opts)
        self.assertEqual(out["value"], {"regularity": "MOVA: sleep times steady"})
        self.assertEqual((out["age_h"], out["modality"]), (2, "imported"))

    def test_no_double_count_or_future_dates(self):
        rows = self.rows[:-1] + [session(2), session(0), session(18), None, {"startTs": True, "endTs": 2}]
        self.assertIsNone(self.query(rows, **self.opts)["value"])
        self.assertIsNone(self.query(self.rows, regularity_min_nights=5, **self.opts)["value"])

    def test_stale_import_does_not_relabel_the_wearable(self):
        self.wearable([wear(1)])
        out = self.query([session(i) for i in range(2, 6)], sleep_file="sleep.jsonl", **self.opts)
        self.assertEqual(out["modality"], "measured")
        side = out["value"]["mova_regularity"]
        self.assertEqual((side["age_h"], side["evidence_tier"]), (26, "stale"))

    def test_missing_malformed_and_oversize_fail_closed(self):
        for data in (None, b"{", b"[]", b'{"sessions":null}', b"\xff",
                     b" " * 131073 + json.dumps({"sessions": self.rows}).encode()):
            if data is not None:
                self.path.write_bytes(data)
            out = self.query(**self.opts)
            self.assertEqual(out["evidence_tier"], "none")
            self.assertIn("MOVA", out["reason"])
