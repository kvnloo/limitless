"""card.v0, kind health: the JSON a health recipe's result renders as (kvnloo/limitless#185, ADR section 6).

JSON only. No renderer is vendored here (the ephemeral-ui renderer is GPL-3.0); a surface that knows
``health-card`` draws ``spec``, every other one shows ``text_fallback``.

    spec = {"v": "card.v0", "kind": "health", "package": str, "title": str, "band": str, "label": str,
            "truth": {"rung", "words", "capped"}, "source": str, "not_for": [str]}

``validate(spec, lane)`` fails closed: an unknown key, markup, a URL or a truth rung above association is
refused in every lane; the ``model`` lane (anything a model wrote or will read) also refuses any digit, since
T1 results are digit-free. The ``hub`` lane is Limitless's own rendering of a raw (T0) grant.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

V = "card.v0"
KIND = "health"
LANES = ("model", "hub")
DIRECTIVE = "health-card"
TEXT_FALLBACK_MAX = 459          # three GSM-7 SMS segments of one hundred fifty-three characters
RUNGS = ("measured", "derived", "association")   # a card may show at most association (recipe.CAP)
_KEYS = {"v", "kind", "package", "title", "band", "label", "truth", "source", "not_for"}
_TRUTH_KEYS = {"rung", "words", "capped"}
_LIMIT = {"package": 64, "title": 80, "band": 16, "label": 120, "source": 120}
_MARKUP = re.compile(r"[<>]|&[a-z#0-9]+;|javascript:", re.IGNORECASE)
_URL = re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.", re.IGNORECASE)
_DIGIT = re.compile(r"[0-9]")


def _strings(v: Any):
    if isinstance(v, str):
        yield v
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _strings(x)
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)


def validate(spec: Any, lane: str) -> tuple[Optional[dict], list[str]]:
    """``(spec, [])`` or ``(None, reasons)``."""
    if lane not in LANES:
        return None, [f"bad_lane: one of {', '.join(LANES)}"]
    if not isinstance(spec, dict):
        return None, ["not_an_object"]
    why = [f"unknown_key: {k}" for k in sorted(set(spec) - _KEYS, key=str)]
    why += [f"missing_key: {k}" for k in sorted(_KEYS - set(spec))]
    if why:
        return None, why
    if spec["v"] != V:
        why.append(f"bad_v: {V}")
    if spec["kind"] != KIND:
        why.append(f"bad_kind: {KIND}")
    for k, n in _LIMIT.items():
        if not isinstance(spec[k], str) or not spec[k].strip() or len(spec[k]) > n:
            why.append(f"bad_{k}: a string of one to {n} characters")
    truth = spec["truth"]
    if not isinstance(truth, dict) or set(truth) != _TRUTH_KEYS:
        why.append("bad_truth: {rung, words, capped}")
    elif truth["rung"] not in RUNGS or not isinstance(truth["words"], str) or not isinstance(truth["capped"], bool):
        why.append("bad_truth: rung measured, derived or association; words a string; capped true or false")
    if not isinstance(spec["not_for"], list) or not all(isinstance(x, str) and x.strip() for x in spec["not_for"]):
        why.append("bad_not_for: a list of strings")
    for s in _strings(spec):
        if _MARKUP.search(s):
            why.append("markup: plain text only")
            break
    for s in _strings(spec):
        if _URL.search(s):
            why.append("url: no links on a health card")
            break
    if lane == "model" and any(_DIGIT.search(s) for k, v in spec.items() if k != "v" for s in _strings(v)):
        why.append("digit: the model lane is digit-free")
    return (None, why) if why else (spec, [])


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def text_fallback(spec: dict) -> str:
    """Plain text for every surface that does not draw the card: the result and the truth label always, then
    the title, the source and what it is not for while they fit in TEXT_FALLBACK_MAX."""
    core = f"{spec['label']} ({spec['truth']['words']})."
    out = core
    for part in (f"{spec['title']}: ", f" Source: {spec['source']}.",
                 f" Not for {', '.join(spec['not_for'])}." if spec["not_for"] else ""):
        cand = part + out if part.endswith(": ") else out + part
        if len(cand) <= TEXT_FALLBACK_MAX:
            out = cand
    return _clip(out, TEXT_FALLBACK_MAX)


def build(package: str, title: str, result: dict, truth: dict, source: str, not_for: list) -> dict:
    """``{spec, text_fallback, hermes_card}``: the card for one recipe result. ``hermes_card`` is the
    ``ctx.post_card`` argument (id, text, directive)."""
    spec = {"v": V, "kind": KIND, "package": _clip(package, _LIMIT["package"]),
            "title": _clip(title, _LIMIT["title"]), "band": _clip(result["band"], _LIMIT["band"]),
            "label": _clip(result["label"], _LIMIT["label"]), "truth": dict(truth),
            "source": _clip(source, _LIMIT["source"]), "not_for": [_clip(x, 80) for x in not_for]}
    text = text_fallback(spec)
    card_id = re.sub(r"[^A-Za-z0-9_-]", "-", f"health-{package}")[:64]
    return {"spec": spec, "text_fallback": text,
            "hermes_card": {"id": card_id, "text": text,
                            "directive": {"name": DIRECTIVE, "attrs": {"spec": json.dumps(spec, ensure_ascii=False)}}}}
