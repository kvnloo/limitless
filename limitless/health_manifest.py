"""health.json: what a health package says it reads, keeps and claims (kvnloo/limitless#183, ADR section 6).

It sits beside the package's plugin.json. ``validate`` is the one boundary: it returns ``(manifest, [])`` or
``(None, reasons)``, each reason ``"<code>: <detail>"``, and it fails closed: an unknown key, a missing key, a
category NOOP does not have, a clinical word anywhere, egress on a recipe or a tier above T1 is refused.

Fields:
  id, version, publisher, description     the package; id matches the Hermes plugin name rule
  kind                                     recipe (data only, run by Limitless) | code (an ordinary plugin)
  recipe                                   recipe packages: the recipe file name beside health.json
  code_sha, egress                         code packages: the commit the reviewer saw, and "none" or https hosts
  categories                               NOOP categories read (CATEGORIES); CATEGORY_MAP names the right one
  history_days, background, window_min     how far back, whether it runs unattended, grant lifetime (15|60|240)
  tier_max                                 T1 (digit-free, the default) or T0 (raw values)
  outputs                                  what it renders: card.v0
  claim_class                              the evidence rung it claims (strength.LADDER)
  outcome, not_for                         what it is about, and what it must not be used for
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Optional

from .strength import LADDER

CATEGORIES = ("sleep", "activity", "heart", "body", "vitals", "nutrition", "cycle", "mindfulness")
# common names a publisher reaches for -> the NOOP category that holds them
CATEGORY_MAP = {"workouts": "activity", "workout": "activity", "steps": "activity", "exercise": "activity",
                "hrv": "heart", "heart_rate": "heart", "resting_heart_rate": "heart", "weight": "body",
                "body_fat": "body", "blood_pressure": "vitals", "spo2": "vitals", "respiratory_rate": "vitals",
                "temperature": "vitals", "food": "nutrition", "water": "nutrition", "menstrual": "cycle",
                "meditation": "mindfulness", "naps": "sleep"}
KINDS = ("recipe", "code")
OUTPUTS = ("card.v0",)
WINDOWS = (15, 60, 240)
TIERS = ("T0", "T1")
MAX_HISTORY_DAYS = 90
REQUIRED = ("id", "version", "publisher", "kind", "description", "categories", "history_days", "background",
            "window_min", "tier_max", "outputs", "claim_class", "outcome", "not_for")
ALLOWED = frozenset(REQUIRED + ("recipe", "code_sha", "egress"))
# dosing and clinical vocabulary: a health package shows patterns, it does not prescribe or diagnose
CLINICAL = re.compile(r"\b(dos(e|es|ing|age)|mg|mcg|milligrams?|prescri\w*|diagnos\w*|treat(s|ment|ing)?|cures?|"
                      r"supplements?|medicat\w*|therap(y|ies|eutic))\b", re.IGNORECASE)
_ID = re.compile(r"^(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_FILE = re.compile(r"^[a-z0-9][a-z0-9_.-]*\.json$")


def category_for(name: Any) -> Optional[str]:
    """The NOOP category for a name: itself when it is one, its CATEGORY_MAP entry, else None."""
    if not isinstance(name, str):
        return None
    return name if name in CATEGORIES else CATEGORY_MAP.get(name)


def manifest_hash(raw: bytes) -> str:
    """sha256 of the exact health.json bytes: what a NOOP grant is bound to."""
    return hashlib.sha256(raw).hexdigest()


def _strings(v: Any):
    if isinstance(v, str):
        yield v
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)
    elif isinstance(v, dict):
        for k, x in v.items():
            yield k
            yield from _strings(x)


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _text(v: Any) -> bool:
    return isinstance(v, str) and 0 < len(v.strip()) <= 500


def validate(m: Any) -> tuple[Optional[dict], list[str]]:
    if not isinstance(m, dict):
        return None, ["not_an_object"]
    r: list[str] = []
    r += [f"unknown_key: {k}" for k in sorted(set(m) - ALLOWED, key=str)]
    r += [f"missing_key: {k}" for k in REQUIRED if k not in m]
    kind = m.get("kind")
    if "kind" in m and kind not in KINDS:
        r.append(f"bad_kind: {kind!r} is not one of {', '.join(KINDS)}")
    if kind == "recipe":
        if "recipe" not in m:
            r.append("missing_key: recipe")
        elif not isinstance(m["recipe"], str) or not _FILE.match(m["recipe"]):
            r.append("bad_recipe: a file name beside health.json, ending .json")
        if "egress" in m:
            r.append("egress_on_recipe: a recipe has no network; remove egress")
        if "code_sha" in m:
            r.append("unknown_key: code_sha (code packages only)")
    if kind == "code":
        if "code_sha" not in m:
            r.append("missing_key: code_sha")
        elif not isinstance(m["code_sha"], str) or not _SHA.match(m["code_sha"]):
            r.append("bad_code_sha: a forty-character lowercase git sha")
        egress = m.get("egress")
        if "egress" not in m:
            r.append("missing_key: egress")
        elif egress != "none" and not (isinstance(egress, list) and egress
                                       and all(isinstance(h, str) and h.startswith("https://") for h in egress)):
            r.append("bad_egress: \"none\" or a list of https:// hosts")
        if "recipe" in m:
            r.append("unknown_key: recipe (recipe packages only)")
    if "id" in m and not (isinstance(m["id"], str) and _ID.match(m["id"])):
        r.append("bad_id: lowercase letters, digits, dots and dashes")
    if "version" in m and not (isinstance(m["version"], str) and _VERSION.match(m["version"])):
        r.append("bad_version: major.minor.patch")
    for k in ("publisher", "description", "outcome"):
        if k in m and not _text(m[k]):
            r.append(f"bad_{k}: a non-empty string up to five hundred characters")
    cats = m.get("categories")
    if "categories" in m:
        if not isinstance(cats, list) or not cats or len(set(map(str, cats))) != len(cats):
            r.append("bad_categories: a non-empty list without repeats")
        else:
            for c in cats:
                if c not in CATEGORIES:
                    mapped = category_for(c)
                    r.append(f"unmapped_category: {c} is not a NOOP category"
                             + (f"; use {mapped}" if mapped else f"; one of {', '.join(CATEGORIES)}"))
    if "history_days" in m and not (_int(m["history_days"]) and 1 <= m["history_days"] <= MAX_HISTORY_DAYS):
        r.append(f"bad_history_days: an integer from one to {MAX_HISTORY_DAYS}")
    if "background" in m and not isinstance(m["background"], bool):
        r.append("bad_background: true or false")
    if "window_min" in m and not (_int(m["window_min"]) and m["window_min"] in WINDOWS):
        r.append("bad_window_min: fifteen, sixty or two hundred forty")
    if "tier_max" in m and m["tier_max"] not in TIERS:
        r.append("bad_tier_max: T1 (digit-free, default) or T0 (raw)")
    if "outputs" in m and not (isinstance(m["outputs"], list) and m["outputs"]
                               and all(o in OUTPUTS for o in m["outputs"])):
        r.append(f"bad_outputs: a list from {', '.join(OUTPUTS)}")
    if "claim_class" in m and m["claim_class"] not in LADDER:
        r.append(f"bad_claim_class: one of {', '.join(LADDER)}")
    if "not_for" in m and not (isinstance(m["not_for"], list) and all(_text(x) for x in m["not_for"])):
        r.append("bad_not_for: a list of strings")
    for s in _strings(m):
        hit = CLINICAL.search(s)
        if hit:
            r.append(f"clinical_word: {hit.group(0)!r}; a health package shows patterns, it does not dose, "
                     "prescribe or diagnose")
            break
    return (None, r) if r else (dict(m), [])
