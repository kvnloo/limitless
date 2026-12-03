"""Opt-in send-only Telegram delivery for kevin-push; no Hermes home or polling.

Set push_telegram_chat_id to the relay's numeric private chat ID, and put the
bot token in ~/.local/state/kevin-push/bot-token (owner-only mode 0600).
This route uses that fixed recipient and ignores Hermes profile/target overrides.
Remove the config key to return to the normal profile sender.
"""
from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import stat
from urllib import request

CHAT_KEY = 'push_telegram_chat_id'
TOKEN = re.compile(r'[0-9]+:[A-Za-z0-9_-]+')
SET = 'set: send-only Telegram relay'
NO_CHAT = 'missing: send-only Telegram relay needs a private numeric chat id'
NO_TOKEN = 'missing: send-only Telegram relay needs an owner-only bot token file'


def selected(cfg):
    return isinstance(cfg, Mapping) and CHAT_KEY in cfg


def _chat(cfg):
    value = cfg.get(CHAT_KEY)
    return value if type(value) is int and 0 < value < 2**52 else None


def _path(env):
    home = env.get('HOME') if env is not None else str(Path.home())
    return Path(home) / '.local/state/kevin-push/bot-token' if home else None


def _private(st):
    return (stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
            and st.st_uid == os.getuid() and 0 < st.st_size <= 256)


def readiness(cfg, env=None):
    """Local readiness only. Never read the token or contact Telegram."""
    if _chat(cfg) is None:
        return NO_CHAT
    path = _path(env)
    try:
        return SET if path is not None and _private(path.lstat()) else NO_TOKEN
    except OSError:
        return NO_TOKEN


def _read_token():
    fd = os.open(_path(None), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        if not _private(os.fstat(f.fileno())):
            return None
        value = f.read(257).decode('ascii').strip()
    return value if len(value) <= 256 and TOKEN.fullmatch(value) else None


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send(cfg, title, text, timeout):
    """Return Telegram's message ID or None. Never echo the token or retry a POST."""
    chat = _chat(cfg)
    if chat is None:
        return None
    try:
        token = _read_token()
        if token is None:
            return None
        req = request.Request(
            f'https://api.telegram.org/bot{token}/sendMessage',
            data=json.dumps({'chat_id': chat, 'text': f'{title}\n\n{text}',
                             'link_preview_options': {'is_disabled': True}}).encode(),
            headers={'Content-Type': 'application/json'}, method='POST',
        )
        opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
        with opener.open(req, timeout=timeout) as response:
            envelope = json.loads(response.read(65536))
        result = envelope['result'] if envelope['ok'] is True else {}
        message_id = result.get('message_id')
        if result['chat']['id'] == chat and type(message_id) is int and message_id > 0:
            return message_id
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # Exception strings may contain the token-bearing URL.
    return None
