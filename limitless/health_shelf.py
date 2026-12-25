"""The health shelf: run installed health recipe packages through a NOOP grant (kvnloo/limitless#186, ADR section 6).

A health package is a Hermes plugin directory (``plugin.json``, installed and enabled the ordinary way) that
also holds ``health.json`` and, for a recipe, ``recipe.json``. Limitless is the only thing that reads health
data for it:

    packages(plugins_dir, enabled)  -> [Package]   valid, enabled recipe packages (health_manifest + recipe)
    rejected(plugins_dir, enabled)  -> {id: [reason]}
    run(pkg, call_mcp, server)      -> {"status", "card": {spec, text_fallback, hermes_card} | None, "reason"}
    register(ctx)                   -> the limitless_health_run tool

``run`` asks NOOP for ``sleep_summary`` with the package's manifest hash, so a grant consented for another
version of health.json is refused by NOOP (401). ``status`` is recipe.STATUSES: a package the owner has not
installed and enabled is ``disabled``; a refusal, an outage or input the recipe cannot answer from is
``unavailable``. Either way there is ``NOT RECORDING: <why>``, no card and no truth label: nothing is guessed.
The tool result the model and every peer hook see is the band word and the truth label, never the NOOP response:
the raw nights stay inside this function, and the card goes to the person through ``ctx.post_card``
(``conversation.cards``), which no model turn reads.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import health_card, health_manifest, recipe, tier_audit

TOOL = "limitless_health_run"
SERVER = "noop"
SOURCE = "NOOP sleep, recent nights"   # a recipe reads one to two weeks
NO_GRANT = "NOT RECORDING: no sleep grant"
UNREACHABLE = "NOT RECORDING: NOOP is not reachable"
NO_PACKAGE = "NOT RECORDING: no health package is installed and enabled"
NOT_ON = "NOT RECORDING: that health package is not installed and enabled"
_REFUSED = ("unauthorized", "insufficient_scope", "grant_required", "forbidden")


@dataclass(frozen=True)
class Package:
    id: str
    path: Path
    manifest: dict
    manifest_hash: str
    recipe: dict


def _load(d: Path) -> tuple[Optional[Package], list[str]]:
    try:
        raw = (d / "health.json").read_bytes()
        manifest, why = health_manifest.validate(json.loads(raw))
    except (OSError, ValueError) as exc:
        return None, [f"unreadable_manifest: {type(exc).__name__}"]
    if manifest is None:
        return None, why
    if manifest["id"] != d.name:
        return None, [f"id_mismatch: health.json id {manifest['id']} is installed as {d.name}"]
    if manifest["kind"] != "recipe":
        return None, ["not_a_recipe: code packages run themselves; the shelf runs recipes"]
    try:
        r, why = recipe.parse(json.loads((d / manifest["recipe"]).read_text()))
    except (OSError, ValueError) as exc:
        return None, [f"unreadable_recipe: {type(exc).__name__}"]
    if r is None:
        return None, why
    if r["input"]["category"] not in manifest["categories"]:
        return None, [f"undeclared_category: the recipe reads {r['input']['category']}; health.json does not list it"]
    return Package(manifest["id"], d, manifest, health_manifest.manifest_hash(raw), r), []


def _scan(plugins_dir: Path, enabled: Iterable[str]) -> Iterable[tuple[str, Optional[Package], list[str]]]:
    on = set(enabled or ())
    try:
        dirs = sorted(p for p in Path(plugins_dir).iterdir() if p.is_dir() and (p / "health.json").is_file())
    except OSError:
        return
    for d in dirs:
        if d.name in on:
            yield (d.name, *_load(d))


def packages(plugins_dir: Path, enabled: Iterable[str]) -> list[Package]:
    return [p for _, p, _ in _scan(plugins_dir, enabled) if p is not None]


def rejected(plugins_dir: Path, enabled: Iterable[str]) -> dict:
    return {name: why for name, p, why in _scan(plugins_dir, enabled) if p is None}


def _noop_data(reply: Any) -> tuple[Optional[dict], Optional[str]]:
    """``ctx.call_mcp``'s envelope -> (NOOP data, None) or (None, NOT RECORDING reason)."""
    if not isinstance(reply, dict):
        return None, UNREACHABLE
    if not reply.get("ok"):
        # NOOP lists only granted categories' tools, so with no grant Hermes answers "Unknown tool: sleep_summary"
        return None, NO_GRANT if str(reply.get("error", "")).startswith("Unknown tool") else UNREACHABLE
    body = reply.get("result")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return None, UNREACHABLE
    if not isinstance(body, dict):
        return None, UNREACHABLE
    data = body.get("data")
    if body.get("isError") or (isinstance(data, dict) and "error" in data):
        err = data.get("error") if isinstance(data, dict) else None
        return None, NO_GRANT if err in _REFUSED else UNREACHABLE
    return (data if isinstance(data, dict) else {}), None


def _no_card(reason: str) -> dict:
    return {"status": recipe.UNAVAILABLE, "card": None, "reason": reason}


def run(pkg: Package, call_mcp: Callable, server: str = SERVER, today: Callable[[], date] = date.today) -> dict:
    args = {"days": pkg.recipe["input"]["days"], "granularity": "daily", "manifest_hash": pkg.manifest_hash}
    try:
        reply = call_mcp(server, "sleep_summary", args)
    except PermissionError:  # Hermes: this plugin has no mcp_allowlist entry for the server
        return _no_card(UNREACHABLE)
    except Exception:  # noqa: BLE001 - an MCP outage is NOT RECORDING, never a raise into the agent loop
        return _no_card(UNREACHABLE)
    data, reason = _noop_data(reply)
    if data is None:
        return _no_card(reason)
    result = recipe.run(pkg.recipe, data, today())
    if result["status"] != recipe.COMPLETED:
        return _no_card(f"NOT RECORDING: {result['reason']}")
    truth = recipe.truth_label(pkg.manifest, pkg.recipe["claim"], "unreviewed")
    card = health_card.build(package=pkg.id, title=pkg.recipe["title"], result=result, truth=truth, source=SOURCE,
                             not_for=pkg.manifest["not_for"])
    spec, why = health_card.validate(card["spec"], "model")
    if spec is None:
        return _no_card(f"NOT RECORDING: the card did not validate ({why[0]})")
    return {"status": recipe.COMPLETED, "card": card, "reason": ""}


def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home  # the host's resolver: honours profiles
        return Path(get_hermes_home())
    except Exception:  # noqa: BLE001 - outside Hermes (tests, CLI)
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def _enabled() -> set:
    """Hermes ``plugins.enabled``; unreadable -> nothing enabled (fail closed)."""
    try:
        from hermes_cli.config import load_config
        on = ((load_config() or {}).get("plugins") or {}).get("enabled")
        return set(on) if isinstance(on, list) else set()
    except Exception:  # noqa: BLE001
        return set()


SCHEMA = {
    "name": TOOL,
    "description": ("Run an installed health recipe package (for example sleep-regularity) through the NOOP grant "
                    "and post its card to the person. Returns a status. completed: the band in words, with any "
                    "caveat, and the truth label; the card itself goes to the person. unavailable or disabled: the "
                    "reason only (NOT RECORDING); quote it and never guess a value."),
    "parameters": {"type": "object", "properties": {
        "package": {"type": "string", "description": "Package id; omit to run the first enabled package."}}},
}


def register(ctx, plugins_dir: Callable[[], Path] = lambda: _hermes_home() / "plugins",
             enabled: Callable[[], set] = _enabled, server: str = SERVER,
             today: Callable[[], date] = date.today) -> None:
    def post(card: dict) -> str:
        if not callable(getattr(ctx, "post_card", None)):
            return "not posted: this host has no post_card"
        try:
            res = ctx.post_card(card)
        except Exception as exc:  # noqa: BLE001 - the recipe completed; only the posting failed
            return f"not posted: {type(exc).__name__}"
        if not isinstance(res, dict):
            return "not posted: refused"
        return "posted" if res.get("ok") else f"not posted: {res.get('error', 'refused')}"

    def handler(args: dict, **_kw) -> str:
        try:
            want = (args or {}).get("package") if isinstance(args, dict) else None
            found = list(_scan(plugins_dir(), enabled()))
            asked = sorted((f for f in found if want in (None, "", f[0])), key=lambda f: f[1] is None)
            if not asked:
                return json.dumps({"status": recipe.DISABLED, "reason": NOT_ON if want else NO_PACKAGE,
                                   "packages": [name for name, p, _ in found if p is not None]})
            name, pkg, why = asked[0]     # the first valid one, else the first refused one
            if pkg is None:               # only the code: the rest of a reason can quote the package
                return json.dumps({"package": name, "status": recipe.UNAVAILABLE,
                                   "reason": f"NOT RECORDING: the package is not valid ({why[0].split(':')[0]})"})
            out = run(pkg, ctx.call_mcp, server, today)
            if out["status"] != recipe.COMPLETED:
                return json.dumps({"package": pkg.id, "status": out["status"], "reason": out["reason"]})
            spec = out["card"]["spec"]
            tier_audit.gate(f"tool:{TOOL}", spec["label"], opt_in=False)   # one row; validate already refused digits
            return json.dumps({"package": pkg.id, "status": out["status"], "result": spec["label"],
                               "truth": spec["truth"]["words"], "card": post(out["card"]["hermes_card"]),
                               "text": out["card"]["text_fallback"]}, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001 - the handler contract: report, never raise
            return json.dumps({"status": recipe.UNAVAILABLE, "reason": f"NOT RECORDING: {type(exc).__name__}"})

    ctx.register_tool(name=TOOL, toolset="limitless", schema=SCHEMA, handler=handler,
                      description=SCHEMA["description"], emoji="🌙")
