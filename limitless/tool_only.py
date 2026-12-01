"""Tool-only mode: config ``tool_only`` true (or "on") registers the plugin's tools and no ``pre_llm_call`` hook.

The two ``pre_llm_call`` hooks (the state card and the catch-up) inject context into a turn; home
policy/RULES.md forbids that, and the sandboxed ``health`` profile (docs/health-network-identity.md section 4)
runs limitless with tools only. Every other hook and registration is unchanged. Off by default: absent, false,
"off" or anything else keeps today's behaviour exactly. Read once at register; a config error means off.
"""
import logging
from typing import Optional

from .state_reader import config

logger = logging.getLogger(__name__)

CONFIG_KEY = "tool_only"
ON = "limitless: tool_only is on in config; no pre_llm_call hook is registered"


def enabled(cfg) -> bool:
    """On only when config ``tool_only`` is True or the string "on"/"true" (any case, trimmed)."""
    v = cfg.get(CONFIG_KEY) if isinstance(cfg, dict) else None
    return v is True or (isinstance(v, str) and v.strip().lower() in ("on", "true"))


def active(cfg: Optional[dict] = None) -> bool:
    """enabled() on the host config (or ``cfg``); logs ON once when on. Never raises: an error is off."""
    try:
        on = enabled(config() if cfg is None else cfg)
    except Exception:  # noqa: BLE001 - config is best effort; the default is off
        return False
    if on:
        logger.info(ON)
    return on
