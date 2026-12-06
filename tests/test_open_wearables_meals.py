"""Energy in from Open Wearables meals: read-only, unknown is never zero, names never leave."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import json
import sys
import unittest
from datetime import timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from limitless import open_wearables_meals as om  # noqa: E402

KEY = "k-SECRET-123"


def http_for(meals, status=200, pages=None):
    seen = []

    def http(url, headers, timeout):
        seen.append((url, headers))
        if "/events/meals" not in url:
            return 200, json.dumps({"first_name": "Kevin"}).encode()
        if status != 200:
            return status, b""
        body = {"data": meals, "pagination": {"has_more": False, "next_cursor": None}, "metadata": {}}
        return 200, json.dumps(body).encode()
    http.seen = seen
    return http


def meal(ts, kcal, name="Oats", device="Pixel Watch"):
    return {"id": "x", "timestamp": ts, "meal_type": "breakfast", "name": name, "calories_kcal": kcal,
            "source": {"provider": "google_health", "device": device}}


class T(unittest.TestCase):
    def fetch(self, http, **kw):
        return om.fetch_meals("http://ow.local:8000", KEY, "2026-12-01", http, user="u-1", tz=timezone.utc, **kw)

    def test_days_sum_and_unknown_is_not_zero(self):
        got = self.fetch(http_for([meal("2026-12-04T08:00:00Z", 400.4), meal("2026-12-04T19:00:00Z", None),
                                   meal("2026-12-05T08:00:00Z", None)]))
        self.assertIsNone(got["reason"])
        self.assertEqual(got["days"], [{"day": "2026-12-04", "meals": 2, "kcal": 400, "unknown_meals": 1},
                                       {"day": "2026-12-05", "meals": 1, "kcal": None, "unknown_meals": 1}])

    def test_names_and_key_never_come_back(self):
        got = self.fetch(http_for([meal("2026-12-04T08:00:00Z", 300, name="secret pancake")]))
        self.assertNotIn("pancake", json.dumps(got))
        self.assertNotIn(KEY, json.dumps(got))

    def test_key_header_and_route(self):
        h = http_for([])
        self.fetch(h)
        url, headers = h.seen[0]
        self.assertIn("/api/v1/users/u-1/events/meals?", url)
        self.assertEqual(headers[om.ow.HEADER], KEY)

    def test_failures_are_plain_reasons(self):
        self.assertEqual(self.fetch(http_for([], 401))["reason"], om.ow.REFUSED)
        self.assertEqual(self.fetch(http_for([], 404))["reason"], om.ow.NOT_FOUND)
        self.assertEqual(om.fetch_meals("", KEY, "2026-12-01", user="u")["reason"], om.ow.NO_URL)
        self.assertEqual(om.fetch_meals("http://h", "", "2026-12-01", user="u")["reason"], om.ow.NO_KEY)

        def boom(*a):
            raise OSError(KEY)
        r = self.fetch(boom)
        self.assertEqual(r["reason"], om.ow.UNREACHABLE)
        self.assertNotIn(KEY, json.dumps(r))

    def test_garbage_rows_and_absurd_days(self):
        got = self.fetch(http_for([meal("not a date", 100), "junk", meal("2026-12-04T08:00:00Z", -5),
                                   meal("2026-12-04T09:00:00Z", True), meal("2026-12-05T08:00:00Z", 25000)]))
        self.assertEqual(got["days"][0]["kcal"], None)
        self.assertEqual(got["days"][0]["unknown_meals"], 2)
        self.assertEqual(got["days"][1]["kcal"], None)


if __name__ == "__main__":
    unittest.main()
