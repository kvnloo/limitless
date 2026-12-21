"""Read only detected sleep boundaries from an opt-in MOVA sleep_summary export."""
import json
from datetime import date, timedelta
from pathlib import Path

from . import regularity
from .envelope import envelope
from .noop_export import night_of

MAX_BYTES = 128 * 1024


def summary(state, cfg, now):
    unavailable = envelope(None, "imported", None, "MOVA sleep summary unavailable")
    name = cfg["mova_sleep_summary_file"]
    if not isinstance(name, str) or not name.strip():
        return unavailable
    try:
        path = state / Path(name).expanduser()
        if not path.is_file():
            return unavailable
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return unavailable
        doc = json.loads(data)
    except (OSError, ValueError, RuntimeError, OverflowError):
        return unavailable
    rows = doc.get("sessions") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or len(rows) > 200:
        return unavailable

    today = date.fromtimestamp(now)
    first = (today - timedelta(days=regularity.MAX_NIGHTS)).isoformat()
    spans = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        a, b = row.get("startTs"), row.get("endTs")
        if type(a) is not int or type(b) is not int or not 0 < a < b <= now or b - a >= regularity.MAX_SPAN_S:
            continue
        night = night_of(a)
        if night and first <= night < today.isoformat():
            # One interval per local night, longest first; never infer minutes asleep.
            spans[night] = max(spans.get(night, ()), (b - a, b, a))
    nights = [{"night": n, "wearable": (a, b)} for n, (_, b, a) in spans.items()]
    result = regularity.regularity(nights, regularity.min_nights(cfg))["wearable"]
    if not result["known"]:
        return envelope(None, "imported", None, "MOVA: too few completed nights")
    label = "MOVA: " + regularity.WORDS[result["pattern"]]
    age = (now - max(b for _, b, _ in spans.values())) / 3600
    return envelope({"regularity": label}, "imported", age)
