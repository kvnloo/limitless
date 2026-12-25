"""Frontier Provocation Brief: bidirectional co-evolution without breaking conscious flow.

Solves the passivity gap in ``propose.py`` and ``night-autonomy.md`` while honoring Limitless's
sacred flow boundaries, anti-sycophancy discipline, and hard canon rules:

    decision = can_surface_provocation(state, peak_brief_spent=False)
    verdict  = validate_provocation(card, out_of_scope_ledger)
    html_doc = render_frontier_brief_html(cards, state, out_of_scope_ledger=ledger)

1. **Sacred Flow Gate (``can_surface_provocation``):**
   Pure function over ``WindowState`` or ``propose_state`` labels. Returns ``HOLD`` with an exact,
   digit-free, clock-free reason whenever ``asleep`` is True or unknown, ``quiet != "on"``,
   ``focus_block == "in a block"`` (or unknown), ``mode == "focused"`` (or unknown/protected),
   ``window != "peak"``, or ``peak_brief_spent`` is True (or unknown). Delivers at most one
   Frontier Provocation Brief per open ``peak`` window, or on explicit user ``pull_request=True``.
2. **Anti-Sycophancy & Grounded Proof Validator (``validate_provocation``):**
   Rejects any provocation unless ``kind`` is one of ``blind_spot``, ``stepping_stone``, or
   ``steelman_challenge``; ``evidence_refs`` holds at least two independent verified primary
   references across distinct domains/artifact namespaces; ``counterargument`` states a substantive
   steelmanned downside; ``falsifiable_test`` names a concrete next check or measured delta;
   ``topic_key`` is not in the ``.out-of-scope`` ledger; and all text respects Limitless hard canon
   boundaries (no drug/supplement dosing, no clinical claims, no shaming/streak nags, no clock-time
   schedules).
3. **Pull-Only HTML Visual Brief Renderer (``render_frontier_brief_html``):**
   Self-contained, phone/desktop responsive HTML board using light/dark CSS variables, displaying
   each validated provocation's blind spot / thesis, independent primary evidence strip, steelman
   counterargument side-by-side with its falsifiable test, and 1-tap Expand / Test / Dismiss actions.

Pure stdlib only, Python 3.9+. Nothing here sends messages or mutates state.
"""
from __future__ import annotations

import hashlib
import html as _html
import os
import re
import shlex
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from . import decision_window, one_tap, out_of_scope

DELIVER = decision_window.DELIVER
HOLD = decision_window.HOLD

KINDS = ("blind_spot", "stepping_stone", "steelman_challenge")
KIND_LABELS = {
    "blind_spot": "Blind Spot",
    "stepping_stone": "Stepping Stone",
    "steelman_challenge": "Steelman Challenge",
}
ALLOWED_MODES = ("none", "brainstorm", "pm", "copilot")
QUIET_HELD = ("off", "quiet tonight", "snoozed")
NON_PEAK_WINDOWS = ("trough", "anytime", "wind_down")

MIN_EVIDENCE_REFS = 2
MIN_TITLE_CHARS = 3
MIN_THESIS_CHARS = 10
MIN_SUBSTANTIVE_CHARS = 15
MIN_SUBSTANTIVE_WORDS = 3

# Public multi-part TLDs so subdomain spoofing (a.example.co.uk vs b.example.co.uk) collapses cleanly.
_TWO_PART_TLDS = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "edu.au", "org.au",
    "co.jp", "ne.jp", "or.jp", "co.nz", "com.br", "co.in", "co.kr",
})

# Non-HTTP primary reference schemes accepted as verifiable artifact references.
_PRIMARY_SCHEMES = frozenset({
    "doi", "arxiv", "artifact", "commit", "pr", "issue", "eval", "benchmark",
    "study", "rfc", "pubmed", "pmid", "sha256",
})
_SCHEME_DOMAIN_ALIAS = {
    "arxiv": "arxiv.org",
    "pubmed": "nih.gov",
    "pmid": "nih.gov",
    "rfc": "rfc-editor.org",
}
_DISALLOWED_SOURCE_TYPES = frozenset({
    "secondary", "rumor", "social", "hype", "opinion", "unverified", "anecdote", "hearsay",
})

_TRIVIAL_COUNTERARGUMENTS = frozenset({
    "none", "n/a", "na", "nothing", "no downside", "no downsides", "no counterargument",
    "no real downside", "no risk", "no risks", "pure upside", "all upside", "obvious",
    "tbd", "todo", "not applicable", "none known", "no objections",
})
_TRIVIAL_TESTS = frozenset({
    "none", "n/a", "na", "nothing", "tbd", "todo", "trust me", "feels right",
    "see how it feels", "no test needed", "not applicable", "just try it", "vibe check",
})

# Limitless hard canon boundaries (README.md Principles).
_DOSING_RE = re.compile(
    r"(?i)(?:"
    r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|ug|iu)\b"
    r"|\b(?:mg|mcg|µg|ug|iu)\s*/\s*(?:day|kg|dose)\b"
    r"|\b(?:melatonin|modafinil|adderall|ritalin|vyvanse|ashwagandha|l-theanine|creatine|"
    r"nootropics?|rapamycin|metformin|semaglutide|ozempic|microdos(?:e|ing))\b"
    r"|\bsupplement\s+(?:stack|protocol|regimen|dos(?:e|ing|age))\b"
    r"|\bdos(?:e|ing|age)\s+of\b"
    r"|\b(?:prescribe|prescribing|prescription)\b"
    r"|\btake\s+\d+(?:\.\d+)?\s*(?:mg|mcg|µg|ug|iu|capsules?|tablets?|pills?)\b"
    r")"
)
_CLINICAL_RE = re.compile(
    r"(?i)(?:"
    r"\bdiagnos(?:e[sd]?|ing|is|tic)\b"
    r"|\bcure[sd]?\b|\bcuring\b"
    r"|\btreat(?:s|ed|ing|ment)?\s+(?:depression|anxiety|adhd|insomnia|burnout|disease|disorder|illness)\b"
    r"|\bclinical(?:ly)?\s+(?:proven|treats?|cures?|diagnos\w*|effective)\b"
    r"|\bmedical\s+(?:advice|diagnosis|treatment|prescription)\b"
    r"|\bprevents?\s+(?:cancer|alzheimer(?:'s)?|dementia|disease|diabetes|heart\s+disease)\b"
    r")"
)
_SHAMING_RE = re.compile(
    r"(?i)(?:"
    r"\byou\s+(?:must|should|need\s+to|failed|missed)\b"
    r"|\b(?:streak|broken\s+streak|don't\s+break\s+the\s+chain)\b"
    r"|\b(?:lazy|guilty|ashamed|shame|pathetic|slacking|fell\s+behind|falling\s+behind|no\s+excuses)\b"
    r")"
)
_CLOCK_NAG_RE = re.compile(
    r"(?i)(?:"
    r"\b\d{1,2}:\d{2}\s*(?:a\.?m\.?|p\.?m\.?)?\b"
    r"|\b\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?|o'clock)\b"
    r"|\bat\s+(?:noon|midnight)\b"
    r"|\bevery\s+(?:day|morning|night|evening)\s+at\b"
    r")"
)

_WS = re.compile(r"\s+")


# --- 1. Sacred Flow Gate -------------------------------------------------------------------------

def _is_strict_bool(value: Any, expected: bool) -> bool:
    return type(value) is bool and value is expected


def can_surface_provocation(
    state: Any,
    *,
    peak_brief_spent: bool = False,
    pull_request: bool = False,
) -> decision_window.Decision:
    """Decide whether a Frontier Provocation Brief may surface now (pure, zero clock reads).

    Accepts either a ``decision_window.WindowState`` or a ``propose_state`` mapping.
    Returns ``Decision(HOLD, reason)`` on any protected or unknown state:
      - ``asleep`` is True or unknown
      - ``quiet != "on"``
      - ``focus_block == "in a block"`` or unknown (or ``WindowState.hold_asks``)
      - ``mode == "focused"`` or unknown/protected (e.g. meditation)
      - ``window != "peak"`` (or low confidence)
      - ``peak_brief_spent`` is True or unknown
    Returns ``Decision(DELIVER, reason)`` only when an open ``peak`` window is confirmed and the
    one-brief-per-peak budget is unspent, OR when ``pull_request=True`` (explicit user pull).
    """
    if _is_strict_bool(pull_request, True):
        return decision_window.Decision(DELIVER, "explicit pull request: delivered on demand")

    if isinstance(state, decision_window.WindowState):
        if state.cls == "asleep":
            return decision_window.Decision(HOLD, "asleep: holds until wake")
        if _is_strict_bool(state.hold_asks, True):
            return decision_window.Decision(HOLD, "focus block running: holds until the block ends")
        if (isinstance(state.confidence, bool)
                or not isinstance(state.confidence, (int, float))
                or state.confidence < decision_window.MIN_CONFIDENCE):
            return decision_window.Decision(
                HOLD, "window confidence too low: holds until a peak window is confirmed"
            )
        if state.cls in NON_PEAK_WINDOWS:
            return decision_window.Decision(HOLD, f"{state.cls} window open: holds until a peak window opens")
        if state.cls != "peak":
            return decision_window.Decision(HOLD, "window unknown: holds until a peak window opens")
        if _is_strict_bool(peak_brief_spent, True):
            return decision_window.Decision(HOLD, "peak brief already spent: at most one brief per peak window")
        if not _is_strict_bool(peak_brief_spent, False):
            return decision_window.Decision(HOLD, "peak brief budget unknown: holds until budget is confirmed")
        since = (
            state.since.strip()
            if isinstance(state.since, str) and state.since.strip() and not any(c.isdigit() for c in state.since)
            else ""
        )
        suffix = f" (since {since})" if since else ""
        return decision_window.Decision(DELIVER, f"peak window open{suffix}: one frontier brief fits now")

    if not isinstance(state, Mapping):
        return decision_window.Decision(HOLD, "state unknown: holds until flow labels are known")

    embedded_ws = None
    if isinstance(state.get("window"), decision_window.WindowState):
        embedded_ws = state["window"]
    elif isinstance(state.get("window_state"), decision_window.WindowState):
        embedded_ws = state["window_state"]

    # 1. Sleep guard
    asleep = state.get("asleep")
    if _is_strict_bool(asleep, True) or (embedded_ws is not None and embedded_ws.cls == "asleep"):
        return decision_window.Decision(HOLD, "asleep: holds until wake")
    if not _is_strict_bool(asleep, False):
        return decision_window.Decision(HOLD, "asleep state unknown: holds until awake is confirmed")

    # 2. Quiet guard (quiet must be strictly "on")
    quiet = state.get("quiet")
    if type(quiet) is str and quiet in QUIET_HELD:
        return decision_window.Decision(HOLD, f"quiet is {quiet}: holds while quiet is active")
    if not (type(quiet) is str and quiet == "on"):
        return decision_window.Decision(HOLD, "quiet state unknown: holds unless quiet is on")

    # 3. Focus-block guard
    focus_block = state.get("focus_block")
    if (type(focus_block) is str and focus_block == "in a block") or (
        embedded_ws is not None and _is_strict_bool(embedded_ws.hold_asks, True)
    ):
        return decision_window.Decision(HOLD, "focus block running: holds until the block ends")
    if not (type(focus_block) is str and focus_block == "between blocks"):
        return decision_window.Decision(HOLD, "focus block state unknown: holds until between blocks")

    # 4. Attention-mode guard (focused, meditation, or unknown all hold)
    mode = state.get("mode")
    if type(mode) is str and mode == "focused":
        return decision_window.Decision(HOLD, "focused mode: holds while attention mode is focused")
    if not (type(mode) is str and mode in ALLOWED_MODES):
        return decision_window.Decision(HOLD, "attention mode unknown or protected: holds until an open mode")

    # 5. Window guard (must be confirmed "peak")
    raw_win = state.get("window")
    if isinstance(raw_win, decision_window.WindowState):
        if (isinstance(raw_win.confidence, bool)
                or not isinstance(raw_win.confidence, (int, float))
                or raw_win.confidence < decision_window.MIN_CONFIDENCE):
            return decision_window.Decision(
                HOLD, "window confidence too low: holds until a peak window is confirmed"
            )
        win: Any = raw_win.cls
    else:
        win = raw_win
    if type(win) is str and win in NON_PEAK_WINDOWS:
        return decision_window.Decision(HOLD, f"{win} window open: holds until a peak window opens")
    if not (type(win) is str and win == "peak"):
        return decision_window.Decision(HOLD, "window unknown: holds until a peak window opens")

    # 6. Peak brief budget guard (at most one brief per open peak window)
    if _is_strict_bool(peak_brief_spent, True):
        return decision_window.Decision(HOLD, "peak brief already spent: at most one brief per peak window")
    if not _is_strict_bool(peak_brief_spent, False):
        return decision_window.Decision(HOLD, "peak brief budget unknown: holds until budget is confirmed")

    return decision_window.Decision(DELIVER, "peak window open: one frontier brief fits now")


# --- 2. Anti-Sycophancy & Grounded Proof Validator -----------------------------------------------

def _base_domain(hostname: str) -> str:
    """Collapse subdomains to a registrable base domain so same-site links cannot spoof independence."""
    host = hostname.strip().lower().rstrip(".")
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    parts = [p for p in host.split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    tail2 = ".".join(parts[-2:])
    if tail2 in _TWO_PART_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail2


def _normalise_domain(raw: str) -> str:
    text = raw.strip().lower()
    if "://" in text:
        parsed = urlparse(text)
        if parsed.hostname:
            return _base_domain(parsed.hostname)
    if "." in text and ":" not in text and "/" not in text:
        return _base_domain(text)
    return text


def _is_safe_http_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    s = url.strip()
    if not s or any(ch.isspace() or ord(ch) < 32 for ch in s):
        return False
    parsed = urlparse(s)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname and "." in parsed.hostname)


def _parse_ref_string(raw: str) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Return ``(domain, artifact_id, safe_url, error)`` for a string reference."""
    s = raw.strip()
    if not s or any(ord(ch) < 32 for ch in s):
        return None, None, None, "empty or malformed evidence reference"
    if "://" in s:
        if any(ch.isspace() for ch in s):
            return None, None, None, f"malformed evidence URL: {s!r}"
        parsed = urlparse(s)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            return None, None, None, f"unsupported evidence URL scheme: {scheme!r}"
        host = (parsed.hostname or "").lower()
        if not host or "." not in host:
            return None, None, None, "evidence URL must name a real primary domain"
        if not parsed.path.strip("/") and not parsed.query:
            return None, None, None, "evidence URL must point to a specific primary document, not a bare domain"
        domain = _base_domain(host)
        artifact = f"{host}{parsed.path.rstrip('/')}"
        if parsed.query:
            artifact += f"?{parsed.query}"
        return domain, artifact.lower(), s, None
    if ":" in s and not any(ch.isspace() for ch in s):
        scheme, body = s.split(":", 1)
        sch = scheme.strip().lower()
        body_clean = body.strip()
        if sch not in _PRIMARY_SCHEMES or len(body_clean) < 3:
            return None, None, None, f"unrecognised primary reference scheme: {sch!r}"
        if sch in _SCHEME_DOMAIN_ALIAS:
            domain = _SCHEME_DOMAIN_ALIAS[sch]
        elif "/" in body_clean:
            ns = body_clean.split("/", 1)[0].strip().lower()
            domain = f"{sch}:{ns}" if ns else sch
        elif "@" in body_clean:
            ns = body_clean.split("@", 1)[0].strip().lower()
            domain = f"{sch}:{ns}" if ns else sch
        else:
            domain = sch
        return domain, f"{sch}:{body_clean.lower()}", None, None
    return None, None, None, "evidence reference must be a verified primary URL or structured artifact URI"


def _parse_evidence_ref(ref: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate one evidence reference; returns ``(normalised_ref, None)`` or ``(None, error)``."""
    if isinstance(ref, str):
        domain, artifact, safe_url, err = _parse_ref_string(ref)
        if err:
            return None, err
        return {
            "domain": domain,
            "artifact_id": artifact,
            "url": safe_url,
            "label": ref.strip(),
            "verified": True,
        }, None

    if not isinstance(ref, Mapping):
        return None, "evidence reference must be a string URI or mapping"

    if "verified" in ref and not _is_strict_bool(ref["verified"], True):
        return None, "evidence reference is not marked verified=True"
    if "primary" in ref and not _is_strict_bool(ref["primary"], True):
        return None, "evidence reference is not a primary source"
    for type_key in ("kind", "source_type"):
        tv = ref.get(type_key)
        if isinstance(tv, str) and tv.strip().lower() in _DISALLOWED_SOURCE_TYPES:
            return None, f"non-primary evidence source type: {tv.strip().lower()}"

    locator = None
    for key in ("url", "uri", "source", "ref"):
        val = ref.get(key)
        if isinstance(val, str) and val.strip():
            locator = val.strip()
            break

    domain: Optional[str] = None
    artifact: Optional[str] = None
    safe_url: Optional[str] = None

    if locator is not None:
        domain, artifact, safe_url, err = _parse_ref_string(locator)
        if err is not None:
            # Never fall back past an explicit URL or dangerous URI scheme.
            lower_loc = locator.lower()
            if "://" in locator or lower_loc.startswith(("javascript:", "data:", "vbscript:", "file:")):
                return None, err
            # Allow structured dict {"source": "repo-eval", "domain": "...", "artifact_id": "..."}
            # only when BOTH domain and artifact_id are explicitly supplied.
            raw_dom = ref.get("domain")
            raw_art = ref.get("artifact_id")
            if isinstance(raw_dom, str) and raw_dom.strip() and isinstance(raw_art, str) and raw_art.strip():
                domain = _normalise_domain(raw_dom)
                artifact = raw_art.strip().lower()
                safe_url = None
            else:
                return None, err
        else:
            raw_art = ref.get("artifact_id")
            if isinstance(raw_art, str) and raw_art.strip():
                artifact = raw_art.strip().lower()
    else:
        raw_dom = ref.get("domain")
        raw_art = ref.get("artifact_id")
        if isinstance(raw_dom, str) and raw_dom.strip() and isinstance(raw_art, str) and len(raw_art.strip()) >= 2:
            domain = _normalise_domain(raw_dom)
            artifact = raw_art.strip().lower()
        else:
            return None, "evidence mapping requires a primary URL/URI or both domain and artifact_id"

    if not domain or not artifact:
        return None, "evidence reference lacks domain or artifact identifier"

    title = ref.get("title")
    label = title.strip() if isinstance(title, str) and title.strip() else (locator or f"{domain}:{artifact}")
    return {
        "domain": domain,
        "artifact_id": artifact,
        "url": safe_url,
        "label": label,
        "verified": True,
    }, None


def _check_substantive(
    value: Any,
    field_name: str,
    trivial_set: frozenset,
    min_chars: int = MIN_SUBSTANTIVE_CHARS,
    min_words: int = MIN_SUBSTANTIVE_WORDS,
) -> Optional[str]:
    if not isinstance(value, str):
        return f"missing {field_name}: must be a non-empty string"
    cleaned = _WS.sub(" ", value).strip()
    if not cleaned:
        return f"missing {field_name}: must be non-empty"
    if cleaned.lower().rstrip(".!") in trivial_set:
        return f"non-substantive {field_name}: placeholder phrasing is rejected"
    if len(cleaned) < min_chars or len(cleaned.split()) < min_words:
        return f"insufficient {field_name}: must state a concrete, substantive statement"
    return None


def _canon_errors(text: str) -> List[str]:
    errors: List[str] = []
    if _DOSING_RE.search(text):
        errors.append("canon boundary: drug or supplement dosing advice is forbidden")
    if _CLINICAL_RE.search(text):
        errors.append("canon boundary: clinical claims or diagnoses are forbidden")
    if _SHAMING_RE.search(text):
        errors.append("canon boundary: shaming or streak nagging is forbidden")
    if _CLOCK_NAG_RE.search(text):
        errors.append("canon boundary: fixed clock-time nags are forbidden")
    return errors


def validate_provocation(
    card: Any,
    out_of_scope_ledger: Optional[Iterable[Any]] = None,
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Validate one Frontier Provocation card against anti-sycophancy, proof, taste, and canon rules.

    Pure function (no I/O, no wall clock). Returns:
        {
            "ok": bool,
            "errors": [str, ...],
            "topic_key": str,
            "concept_hash": Optional[str],
            "kind": Optional[str],
            "evidence_domains": [str, ...],
            "evidence_count": int,
            "parsed_refs": [dict, ...],
            "out_of_scope": bool,
        }
    """
    if not isinstance(card, Mapping):
        return {
            "ok": False,
            "errors": ["card must be a mapping"],
            "topic_key": "",
            "concept_hash": None,
            "kind": None,
            "evidence_domains": [],
            "evidence_count": 0,
            "parsed_refs": [],
            "out_of_scope": False,
        }

    errors: List[str] = []

    # Topic key & .out-of-scope check
    raw_topic = card.get("topic_key")
    topic = out_of_scope.normalise_topic(raw_topic)
    chash: Optional[str] = None
    oos_hit = False
    if not topic:
        errors.append("missing topic_key: must be a non-empty string")
    else:
        chash = out_of_scope.concept_hash(topic)
        if out_of_scope.is_out_of_scope(topic, out_of_scope_ledger, now=now):
            oos_hit = True
            errors.append("topic is in out-of-scope ledger: previously rejected concepts never resurface")

    # Kind
    kind = card.get("kind")
    valid_kind: Optional[str] = None
    if type(kind) is str and kind in KINDS:
        valid_kind = kind
    else:
        errors.append(f"invalid kind: must be one of {', '.join(KINDS)}")

    # Title & thesis
    title = card.get("title")
    if not isinstance(title, str) or len(_WS.sub(" ", title).strip()) < MIN_TITLE_CHARS:
        errors.append("missing title: must be a clear non-empty title")
    thesis = card.get("thesis")
    if not isinstance(thesis, str) or len(_WS.sub(" ", thesis).strip()) < MIN_THESIS_CHARS:
        errors.append("missing thesis: must state the provocation clearly")

    # Evidence references: >= 2 independent verified primary references across distinct domains/artifacts
    raw_refs = card.get("evidence_refs")
    parsed_refs: List[Dict[str, Any]] = []
    domains: List[str] = []
    artifacts: set = set()
    if not isinstance(raw_refs, (list, tuple)) or len(raw_refs) == 0:
        errors.append("missing evidence_refs: requires at least two independent verified primary references")
    else:
        for idx, ref in enumerate(raw_refs):
            parsed, err = _parse_evidence_ref(ref)
            if err is not None:
                errors.append(f"evidence_refs[{idx}]: {err}")
                continue
            assert parsed is not None
            parsed_refs.append(parsed)
            if parsed["domain"] not in domains:
                domains.append(parsed["domain"])
            artifacts.add(parsed["artifact_id"])

        if len(parsed_refs) < MIN_EVIDENCE_REFS:
            errors.append(
                "insufficient evidence: requires at least two independent verified primary references"
            )
        elif len(domains) < MIN_EVIDENCE_REFS:
            errors.append(
                "duplicate evidence domains: requires at least two distinct primary domains or namespaces"
            )
        elif len(artifacts) < MIN_EVIDENCE_REFS:
            errors.append(
                "duplicate evidence artifacts: requires at least two distinct primary artifact references"
            )

    # Anti-sycophancy steelmanned counterargument
    ca_err = _check_substantive(card.get("counterargument"), "counterargument", _TRIVIAL_COUNTERARGUMENTS)
    if ca_err:
        errors.append(ca_err)

    # Falsifiable test
    ft_err = _check_substantive(card.get("falsifiable_test"), "falsifiable_test", _TRIVIAL_TESTS)
    if ft_err:
        errors.append(ft_err)

    # Hard canon boundaries across all card text
    combined_parts = [
        str(card.get(k))
        for k in ("topic_key", "title", "thesis", "counterargument", "falsifiable_test")
        if isinstance(card.get(k), str)
    ]
    if combined_parts:
        errors.extend(_canon_errors("\n".join(combined_parts)))

    independent_count = min(len(domains), len(artifacts))
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "topic_key": topic,
        "concept_hash": chash,
        "kind": valid_kind,
        "evidence_domains": domains,
        "evidence_count": independent_count,
        "parsed_refs": parsed_refs,
        "out_of_scope": oos_hit,
    }


def filter_provocations(
    cards: Any,
    out_of_scope_ledger: Optional[Iterable[Any]] = None,
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Validate a batch of candidate cards and split into ``accepted`` and ``rejected`` lists."""
    if isinstance(cards, Mapping):
        items: Iterable[Any] = (cards,)
    elif cards is None or isinstance(cards, (str, bytes)):
        items = ()
    else:
        items = cards
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for card in items:
        verdict = validate_provocation(card, out_of_scope_ledger, now=now)
        if verdict["ok"]:
            accepted.append({"card": dict(card), "validation": verdict})
        else:
            rejected.append({"card": card, "validation": verdict})
    return {"accepted": accepted, "rejected": rejected}


# --- 3. Pull-Only HTML Visual Brief Renderer (Bret Victor style) ---------------------------------

_BRIEF_CSS = """
:root {
  color-scheme: light dark;
  --fp-bg: var(--background, #f6f4ef);
  --fp-card: var(--card, #ffffff);
  --fp-ink: var(--foreground, #1d2228);
  --fp-muted: var(--muted-foreground, #5a636d);
  --fp-border: var(--border, #ded9cf);
  --fp-accent: var(--accent, #22577a);
  --fp-accent-soft: color-mix(in srgb, var(--fp-accent) 12%, transparent);
  --fp-warn: var(--warning, #9a6110);
  --fp-warn-soft: color-mix(in srgb, var(--fp-warn) 12%, transparent);
  --fp-ok: var(--success, #2a6f4e);
  --fp-ok-soft: color-mix(in srgb, var(--fp-ok) 12%, transparent);
  --fp-danger: var(--destructive, #9b2c2c);
  --fp-radius: var(--radius, 12px);
  --fp-sans: var(--font-sans, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif);
  --fp-mono: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
}
@media (prefers-color-scheme: dark) {
  :root {
    --fp-bg: var(--background, #14171a);
    --fp-card: var(--card, #1c2025);
    --fp-ink: var(--foreground, #e8e6e1);
    --fp-muted: var(--muted-foreground, #9aa2ab);
    --fp-border: var(--border, #2e343b);
    --fp-accent: var(--accent, #6db1df);
    --fp-warn: var(--warning, #e0a94c);
    --fp-ok: var(--success, #5ec08f);
    --fp-danger: var(--destructive, #e07070);
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }
body {
  margin: 0;
  padding: 1rem;
  background: var(--fp-bg);
  color: var(--fp-ink);
  font: 15px/1.55 var(--fp-sans);
}
.board { max-width: 760px; margin: 0 auto; display: grid; gap: 1rem; }
.topbar {
  background: var(--fp-card);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius);
  padding: 1rem 1.15rem;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 0.6rem;
}
.topbar h1 { margin: 0; font-size: 1.25rem; font-weight: 650; letter-spacing: -0.01em; }
.subtitle { margin: 0.2rem 0 0; color: var(--fp-muted); font-size: 0.88rem; }
.gate-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.25rem 0.65rem;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 650;
  letter-spacing: 0.02em;
  text-transform: uppercase;
}
.gate-deliver { background: var(--fp-ok-soft); color: var(--fp-ok); }
.gate-hold { background: var(--fp-warn-soft); color: var(--fp-warn); }
.gate-reason { width: 100%; margin: 0.3rem 0 0; font-size: 0.85rem; color: var(--fp-muted); }
.card {
  background: var(--fp-card);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius);
  padding: 1.15rem 1.2rem;
  display: grid;
  gap: 0.9rem;
  transition: opacity 0.2s ease;
}
.card.is-dismissed { opacity: 0.45; }
.card-head { display: flex; flex-wrap: wrap; gap: 0.45rem; align-items: center; }
.badge {
  padding: 0.18rem 0.55rem;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 650;
  background: var(--fp-accent-soft);
  color: var(--fp-accent);
}
.topic-chip {
  font-family: var(--fp-mono);
  font-size: 0.76rem;
  color: var(--fp-muted);
  border: 1px solid var(--fp-border);
  border-radius: 999px;
  padding: 0.14rem 0.5rem;
}
.card h2 { margin: 0; font-size: 1.12rem; line-height: 1.3; overflow-wrap: anywhere; }
.thesis { margin: 0; overflow-wrap: anywhere; }
.section-label {
  margin: 0 0 0.4rem;
  font-size: 0.74rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--fp-muted);
}
.evidence-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
}
.evidence-item {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.3rem 0.6rem;
  border: 1px solid var(--fp-border);
  border-radius: 8px;
  font-size: 0.82rem;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.evidence-domain {
  font-family: var(--fp-mono);
  font-size: 0.74rem;
  font-weight: 650;
  color: var(--fp-accent);
}
.evidence-item a { color: var(--fp-ink); text-decoration: underline; text-underline-offset: 2px; }
.contrast {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 0.75rem;
}
.panel {
  border-radius: 10px;
  padding: 0.8rem 0.9rem;
  border: 1px solid var(--fp-border);
  overflow-wrap: anywhere;
}
.panel-counter { border-left: 3px solid var(--fp-warn); background: var(--fp-warn-soft); }
.panel-test { border-left: 3px solid var(--fp-ok); background: var(--fp-ok-soft); }
.panel p { margin: 0; font-size: 0.92rem; }
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
  padding-top: 0.4rem;
  border-top: 1px solid var(--fp-border);
}
.action-btn {
  appearance: none;
  cursor: pointer;
  min-height: 40px;
  padding: 0.45rem 0.85rem;
  border-radius: 8px;
  border: 1px solid var(--fp-border);
  background: transparent;
  color: var(--fp-ink);
  font: 600 0.84rem/1 var(--fp-sans);
  display: inline-flex;
  align-items: center;
}
.action-btn:hover { border-color: var(--fp-accent); }
.action-btn.primary { border-color: var(--fp-ok); color: var(--fp-ok); }
.action-btn.dismiss { border-color: var(--fp-danger); color: var(--fp-danger); }
details.expand-box { width: 100%; }
details.expand-box > summary { list-style: none; display: inline-flex; }
details.expand-box > summary::-webkit-details-marker { display: none; }
.expand-body {
  margin-top: 0.6rem;
  padding: 0.7rem 0.85rem;
  border: 1px dashed var(--fp-border);
  border-radius: 8px;
  font-size: 0.82rem;
  color: var(--fp-muted);
  display: grid;
  gap: 0.35rem;
}
.expand-body code { font-family: var(--fp-mono); color: var(--fp-ink); overflow-wrap: anywhere; }
.action-status { font-size: 0.82rem; color: var(--fp-muted); min-height: 1.2em; }
.reply-line { margin: 0; font-size: 0.82rem; color: var(--fp-muted); }
.empty-state {
  background: var(--fp-card);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius);
  padding: 1.5rem 1.25rem;
  color: var(--fp-muted);
}
.footer-note { font-size: 0.82rem; color: var(--fp-muted); margin: 0; }
@media (prefers-reduced-motion: reduce) {
  * { animation: none !important; transition: none !important; }
}
""".strip()

_BRIEF_JS = """
(function () {
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest("button[data-action]");
    if (!btn) return;
    var card = btn.closest(".card");
    if (!card) return;
    var action = btn.dataset.action || "";
    var topic = card.dataset.topic || "";
    var status = card.querySelector(".action-status");
    if (action === "dismiss") {
      card.classList.add("is-dismissed");
      if (status) {
        status.textContent = "Marked dismissed locally. Persist with: limitless-frontier-board --dismiss " + topic + " --write";
      }
    } else if (action === "test") {
      card.classList.remove("is-dismissed");
      if (status) {
        status.textContent = "Queued falsifiable check for " + topic + ".";
      }
    }
  });
})();
""".strip()


def _esc(text: Any) -> str:
    return _html.escape("" if text is None else str(text), quote=True)


def _render_evidence_item(ref: Mapping[str, Any]) -> str:
    domain = _esc(ref.get("domain", ""))
    label = _esc(ref.get("label", ""))
    url = ref.get("url")
    if isinstance(url, str) and _is_safe_http_url(url):
        href = _esc(url.strip())
        target = f'<a href="{href}" target="_blank" rel="noopener noreferrer">{label}</a>'
    else:
        target = f"<span>{label}</span>"
    return f'<li class="evidence-item"><span class="evidence-domain">{domain}</span>{target}</li>'


def _render_card_html(card: Mapping[str, Any], verdict: Mapping[str, Any]) -> str:
    kind = str(verdict.get("kind") or "")
    kind_label = _esc(KIND_LABELS.get(kind, kind))
    topic = _esc(verdict.get("topic_key") or "")
    chash = _esc(verdict.get("concept_hash") or "")
    title = _esc(card.get("title") or "")
    thesis = _esc(card.get("thesis") or "")
    counter = _esc(card.get("counterargument") or "")
    ftest = _esc(card.get("falsifiable_test") or "")
    refs_html = "\n".join(_render_evidence_item(r) for r in verdict.get("parsed_refs") or ())
    domains_text = _esc(", ".join(verdict.get("evidence_domains") or ()))
    reply_text = _esc(one_tap.choices_line(("Expand", "Test", "Dismiss")))
    raw_topic = str(verdict.get("topic_key") or "")
    dismiss_cmd = _esc(f"limitless-frontier-board --dismiss {shlex.quote(raw_topic)} --write")

    return (
        f'<article class="card" data-topic="{topic}" data-hash="{chash}">\n'
        f'  <div class="card-head">'
        f'<span class="badge">{kind_label}</span>'
        f'<span class="topic-chip">{topic}</span>'
        f'</div>\n'
        f'  <h2>{title}</h2>\n'
        f'  <p class="thesis">{thesis}</p>\n'
        f'  <section aria-label="Verified primary evidence">\n'
        f'    <p class="section-label">Verified Primary Evidence ({verdict.get("evidence_count", 0)} independent sources)</p>\n'
        f'    <ul class="evidence-list">\n{refs_html}\n    </ul>\n'
        f'  </section>\n'
        f'  <div class="contrast">\n'
        f'    <section class="panel panel-counter" aria-label="Steelman counterargument">\n'
        f'      <p class="section-label">Steelman Counterargument</p>\n'
        f'      <p>{counter}</p>\n'
        f'    </section>\n'
        f'    <section class="panel panel-test" aria-label="Falsifiable test">\n'
        f'      <p class="section-label">Falsifiable Test</p>\n'
        f'      <p>{ftest}</p>\n'
        f'    </section>\n'
        f'  </div>\n'
        f'  <div class="actions">\n'
        f'    <button type="button" class="action-btn primary" data-action="test">Test</button>\n'
        f'    <button type="button" class="action-btn dismiss" data-action="dismiss">Dismiss</button>\n'
        f'    <details class="expand-box">\n'
        f'      <summary class="action-btn">Expand</summary>\n'
        f'      <div class="expand-body">\n'
        f'        <div>Concept hash: <code>{chash}</code></div>\n'
        f'        <div>Independent domains: <code>{domains_text}</code></div>\n'
        f'        <div>Out-of-scope CLI: <code>{dismiss_cmd}</code></div>\n'
        f'      </div>\n'
        f'    </details>\n'
        f'    <div class="action-status" role="status" aria-live="polite"></div>\n'
        f'  </div>\n'
        f'  <p class="reply-line">{reply_text}</p>\n'
        f'</article>'
    )


def render_frontier_brief_html(
    cards: Iterable[Any],
    state: Any = None,
    *,
    out_of_scope_ledger: Optional[Iterable[Any]] = None,
    peak_brief_spent: bool = False,
    now: Optional[float] = None,
) -> str:
    """Render a self-contained, pull-only HTML Frontier Provocation Brief board (pure).

    Only cards that pass ``validate_provocation(card, out_of_scope_ledger, now=now)`` are rendered.
    Displays the live Sacred Flow Gate verdict from ``can_surface_provocation`` honestly in the
    header while still allowing pull-only inspection. Every dynamic value is HTML-escaped.
    """
    gate = can_surface_provocation(state, peak_brief_spent=peak_brief_spent)
    filtered = filter_provocations(cards, out_of_scope_ledger, now=now)
    accepted = filtered["accepted"]
    rejected_count = len(filtered["rejected"])

    gate_cls = "gate-deliver" if gate.action == DELIVER else "gate-hold"
    gate_label = _esc(f"Proactive gate: {gate.action}")
    gate_reason = _esc(gate.reason)

    if accepted:
        body_html = "\n".join(_render_card_html(item["card"], item["validation"]) for item in accepted)
    else:
        body_html = (
            '<section class="empty-state">'
            'No verified frontier provocations ready right now. Silence is the default.'
            '</section>'
        )

    footer_html = ""
    if rejected_count:
        noun = "card" if rejected_count == 1 else "cards"
        footer_html = (
            f'<p class="footer-note">Filtered out {rejected_count} {noun} that did not pass '
            f'independent evidence, anti-sycophancy, canon, or out-of-scope checks.</p>'
        )

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '  <meta name="color-scheme" content="light dark">\n'
        "  <title>Frontier Provocation Brief</title>\n"
        f"  <style>\n{_BRIEF_CSS}\n  </style>\n"
        "</head>\n"
        "<body>\n"
        '  <main class="board">\n'
        '    <header class="topbar">\n'
        "      <div>\n"
        "        <h1>Frontier Provocation Brief</h1>\n"
        '        <p class="subtitle">Pull-only visual brief &middot; Verified primary evidence &middot; Steelman + falsifiable test</p>\n'
        "      </div>\n"
        f'      <span class="gate-pill {gate_cls}">{gate_label}</span>\n'
        f'      <p class="gate-reason">{gate_reason}</p>\n'
        "    </header>\n"
        f"    {body_html}\n"
        f"    {footer_html}\n"
        "  </main>\n"
        f"  <script>\n{_BRIEF_JS}\n  </script>\n"
        "</body>\n"
        "</html>\n"
    )


def write_brief_html(target_path: Any, html_text: str) -> str:
    """Atomically write rendered HTML brief to ``target_path`` with mode 0600 (or hash-named inside a dir)."""
    p = Path(target_path)
    if p.is_dir():
        digest = hashlib.sha256(html_text.encode("utf-8")).hexdigest()[:16]
        p = p / f"frontier-{digest}.html"
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".frontier-", suffix=".tmp", dir=str(p.parent))
    closed = False
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            closed = True
            fh.write(html_text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, p)
    except BaseException:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(p)
