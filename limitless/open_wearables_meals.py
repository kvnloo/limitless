"""Energy in from a self-hosted Open Wearables server: confirmed meals, read next to sleep and activity.

    got = fetch_meals(base_url, api_key, since, user=user_id, http=None, until=None, tz=None)
    # {"days": [{"day": "YYYY-MM-DD", "meals": int, "kcal": int | None, "unknown_meals": int}, ...],
    #  "reason": str | None, "skipped": {"demo": int}}

Route: backend/app/api/routes/v1/events.py ``list_meals``,
``GET {base}/api/v1/users/{user_id}/events/meals?start_date=...&end_date=...[&cursor=...]``, same key header and
paging as open_wearables.py (which supplies the http callable, the failure reasons and the demo guard). A Meal has
``timestamp``, ``calories_kcal`` (null when the source gave none), ``meal_type``, ``name`` and ``source``.

Read-only and off by default (config ``open_wearables_export`` must be dry_run or write, like the sleep read).
Open Wearables has no public create-meal route: meals reach it from a provider or the mobile SDK sync, so this
module only reads. A meal without kcal is counted as ``unknown_meals``: unknown is never zero, and a day whose
meals all lack kcal has ``kcal: None``. Names are never returned (a meal name is the person's food diary, kept
out of prompts). Never raises, never writes; no reason carries the key, the URL or the user id.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlencode

from . import open_wearables as ow

Http = ow.Http
MAX_DAY_KCAL = 20000          # a day above this is a bad record, not a diary


def endpoint(base_url: str, user: str) -> str:
    return ow.endpoint(base_url, user)[: -len("/events/sleep")] + "/events/meals"


def meals(base_url: str, key: str, user: str, since, until, http: Http, timeout: float) -> list:
    out, cursor = [], None
    for _ in range(ow.MAX_PAGES):
        q = {"start_date": ow._day(since), "end_date": ow._day(until), "limit": ow.PAGE_LIMIT}
        if cursor:
            q["cursor"] = cursor
        got = ow._get(http, endpoint(base_url, user) + "?" + urlencode(q), key, timeout)
        out += got["data"]
        pag = got.get("pagination") if isinstance(got.get("pagination"), dict) else {}
        cursor = pag.get("next_cursor")
        if pag.get("has_more") is not True or not isinstance(cursor, str) or not cursor:
            break
    return out


def _kcal(m: dict) -> Optional[float]:
    v = m.get("calories_kcal")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        return None
    return float(v)


def _local_day(ts, tz) -> Optional[str]:
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date().isoformat() if tz is not None else dt.astimezone().date().isoformat()


def days(items: list, tz=None) -> list:
    """Meals folded into one row per local day, oldest first."""
    by: dict = {}
    for m in items:
        if not isinstance(m, dict):
            continue
        day = _local_day(m.get("timestamp"), tz)
        if day is None:
            continue
        row = by.setdefault(day, {"day": day, "meals": 0, "kcal": None, "unknown_meals": 0})
        row["meals"] += 1
        k = _kcal(m)
        if k is None:
            row["unknown_meals"] += 1
        else:
            row["kcal"] = (row["kcal"] or 0.0) + k
    out = []
    for day in sorted(by):
        r = by[day]
        if r["kcal"] is not None:
            r["kcal"] = int(round(r["kcal"])) if r["kcal"] <= MAX_DAY_KCAL else None
        out.append(r)
    return out


def fetch_meals(base_url, api_key, since, http: Optional[Http] = None, *, user=None, until=None, tz=None,
                timeout: float = ow.TIMEOUT_S, cfg=None) -> dict:
    def empty(reason):
        return {"days": [], "reason": reason, "skipped": {}}

    if not isinstance(base_url, str) or not base_url.strip():
        return empty(ow.NO_URL)
    from urllib.parse import urlsplit
    sp = urlsplit(base_url.strip())
    if sp.scheme not in ("http", "https") or not sp.netloc:
        return empty(ow.BAD_URL)
    if not isinstance(user, str) or not user.strip():
        return empty(ow.NO_USER)
    if not isinstance(api_key, str) or not api_key.strip():
        return empty(ow.NO_KEY)
    until = date.today() + timedelta(days=1) if until is None else until
    h = http or ow.urllib_get
    try:
        items = meals(base_url, api_key.strip(), user, since, until, h, timeout)
    except ow._Fail as e:
        return empty(str(e))
    except Exception:  # noqa: BLE001 - never a traceback, never the exception's text
        return empty(ow.UNREACHABLE)
    if items and ow.seed_user(h, base_url, api_key.strip(), user, timeout):
        items, demo = [], len(items)
    else:
        items, demo = ow.drop_demo(items, cfg)
    if demo and not items:
        out = empty(ow.mock_guard.ONLY_DEMO)
        out["skipped"] = {"demo": demo}
        return out
    out = empty(None)
    out["days"] = days(items, tz)
    out["skipped"] = {"demo": demo} if demo else {}
    return out
