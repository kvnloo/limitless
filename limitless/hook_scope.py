"""Domain scope for the two ``pre_llm_call`` hooks (state card, catch-up).

Both hooks used to inject on every turn of every chat, whatever it was about. Now they inject only when the user is
asking about themself: a short, user-typed message that names a limitless topic (sleep, readiness, energy, focus,
habits, bedtime, the decision window, the wearable) together with a first-person word ("how did I sleep", "my focus is
shot"), or that names limitless itself. Any other turn gets None, 0 bytes:

- scheduled and delegated turns (platform ``cron`` / ``subagent``): no user typed them;
- long messages (over ``MAX_CHARS``) and skill invocations: work prompts, which say health / focus / stress in passing
  (the tek cron leak: a 61 KB ``upstream-contribution`` skill prompt got a 225 B card);
- a short work turn with a domain word but no first person ("fix the health check").

Everything else is pull-based: the ``limitless_*`` tools return the same card on request. Config ``hook_scope``:
absent / "domain" = this scoping; "always" = the old every-turn injection; "off" = never (same as tool_only for these
two hooks). Read at register; an error means domain.
"""
import functools
import logging
import re
from typing import Callable, Optional

from .state_reader import config

logger = logging.getLogger(__name__)

CONFIG_KEY = "hook_scope"
MAX_CHARS = 2048
UNATTENDED_PLATFORMS = frozenset({"cron", "subagent"})
SKILL_INVOKED = re.compile(r"^\s*\[(?:IMPORTANT|SYSTEM): The user has invoked", re.I)
NAMED = re.compile(r"\blimitless\b", re.I)
DOMAIN = re.compile(
    r"\b(sleep(?:ing|y)?|slept|nap|insomnia|bed ?time|wind[- ]?down|wake[- ]?up|woke|readiness|recover(?:y|ed)?|"
    r"energy|tired|fatigue|exhausted|focus(?:ed)?|habits?|streak|decision window|hrv|resting heart|"
    r"heart rate|work ?out|wearable|oura|whoop|garmin|apple watch|weigh(?:t|-in)|health|"
    r"burn(?:ed|t)? ?out|stress(?:ed)?|memory palace|anki|flashcards?)\b", re.I)
SELF = re.compile(r"\b(i|i'm|im|i've|i'd|i'll|me|my|myself|mine)\b", re.I)


def mode(cfg: Optional[dict] = None) -> str:
    """"domain" (default), "always" or "off". Never raises."""
    try:
        v = (config() if cfg is None else cfg).get(CONFIG_KEY)
    except Exception:  # noqa: BLE001 - config is best effort
        return "domain"
    v = v.strip().lower() if isinstance(v, str) else ""
    return v if v in ("always", "off") else "domain"


def in_domain(user_message, platform=None) -> bool:
    """True only for a short, user-typed turn about the user's own sleep / energy / focus / habits, or naming limitless."""
    if not isinstance(user_message, str) or len(user_message) > MAX_CHARS or SKILL_INVOKED.match(user_message):
        return False
    if isinstance(platform, str) and platform.strip().lower() in UNATTENDED_PLATFORMS:
        return False
    return bool(NAMED.search(user_message)) or bool(DOMAIN.search(user_message) and SELF.search(user_message))


def scoped(hook: Callable[..., Optional[dict]], cfg: Optional[dict] = None) -> Callable[..., Optional[dict]]:
    """``hook`` that runs only for a domain message (or always / never, per config). A skipped turn runs nothing."""
    m = mode(cfg)

    @functools.wraps(hook)
    def pre_llm_call(**kwargs) -> Optional[dict]:
        if m == "off" or (m == "domain" and not in_domain(kwargs.get("user_message"), kwargs.get("platform"))):
            return None
        return hook(**kwargs)

    return pre_llm_call
