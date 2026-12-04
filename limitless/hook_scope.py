"""Domain scope for the two ``pre_llm_call`` hooks (state card, catch-up).

Both hooks used to inject on every turn of every chat, whatever it was about. Now they inject only when the user's own
message is in the limitless domain (sleep, readiness, energy, focus, habits, bedtime, the decision window, the
wearable, "limitless"); any other turn gets None, 0 bytes. Everything else is pull-based: the ``limitless_*`` tools
return the same card on request. Config ``hook_scope``: absent / "domain" = this scoping; "always" = the old
every-turn injection; "off" = never (same as tool_only for these two hooks). Read at register; an error means domain.
"""
import functools
import logging
import re
from typing import Callable, Optional

from .state_reader import config

logger = logging.getLogger(__name__)

CONFIG_KEY = "hook_scope"
DOMAIN = re.compile(
    r"\b(limitless|sleep(?:ing|y)?|slept|nap|insomnia|bed ?time|wind[- ]?down|wake[- ]?up|woke|readiness|recover(?:y|ed)?|"
    r"energy|tired|fatigue|exhausted|focus(?:ed)?|habits?|streak|decision window|hrv|resting heart|"
    r"heart rate|workout|wearable|oura|whoop|garmin|apple watch|weigh(?:t|-in)|health|"
    r"burn ?out|stress(?:ed)?|memory palace|anki|flashcards?)\b", re.I)


def mode(cfg: Optional[dict] = None) -> str:
    """"domain" (default), "always" or "off". Never raises."""
    try:
        v = (config() if cfg is None else cfg).get(CONFIG_KEY)
    except Exception:  # noqa: BLE001 - config is best effort
        return "domain"
    v = v.strip().lower() if isinstance(v, str) else ""
    return v if v in ("always", "off") else "domain"


def in_domain(user_message) -> bool:
    return isinstance(user_message, str) and bool(DOMAIN.search(user_message))


def scoped(hook: Callable[..., Optional[dict]], cfg: Optional[dict] = None) -> Callable[..., Optional[dict]]:
    """``hook`` that runs only for a domain message (or always / never, per config). A skipped turn runs nothing."""
    m = mode(cfg)

    @functools.wraps(hook)
    def pre_llm_call(**kwargs) -> Optional[dict]:
        if m == "off" or (m == "domain" and not in_domain(kwargs.get("user_message"))):
            return None
        return hook(**kwargs)

    return pre_llm_call
