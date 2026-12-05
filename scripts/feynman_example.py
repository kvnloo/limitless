"""The synthetic Feynman day in docs/feynman.md: python3 -I scripts/feynman_example.py

The repo's synthetic fixture state (tests/fixtures/state) copied to a temporary dir, synthetic topics in a
temporary config, a fixed clock and window bands that put the fixture's wake in a trough. It prints one day's
cues in order: the wake brief's line, the state card's trough turn (the real pre_llm_call hook), the MIQ push body,
then an answer with a gap saved through limitless_capture, the next wake's relearn line and limitless_feynman with
and without the raw opt-in. Reads no real state, writes nothing outside the temporary dir, sends nothing.
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from limitless import brief_post, card, explain_back, feynman, jobs, jobs_runner, plugin  # noqa: E402
from limitless.state_reader import StateReader  # noqa: E402

NOW = 1894708800.0                 # the fixture clock; the fixture's wake is about five hours before it
DAY = 86400.0
TODAY = date(2030, 1, 15)
TROUGH = {"peak": [6, 8], "trough": [1, 6]}
TOPICS = ["synthetic topic alpha", "synthetic topic beta"]
ANSWER = "Alpha spreads out over time. I could not explain why it never runs backwards."


def tool(name, args, env, now):
    with mock.patch.dict(os.environ, env), mock.patch("time.time", return_value=now):
        out = json.loads(plugin._handler(plugin.TOOLS[name][1], name)(args))
    raw = " (LIMITLESS_RAW_IN_PROMPT=1)" if env.get("LIMITLESS_RAW_IN_PROMPT") == "1" else ""
    print(f"$ {name} {json.dumps(args, ensure_ascii=False)}{raw}")
    print(json.dumps(out, ensure_ascii=False, sort_keys=True))


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    st = root / "state"
    shutil.copytree(REPO / "tests" / "fixtures" / "state", st)
    cfg = root / "config.json"
    cfg.write_text(json.dumps({"work_queue_dir": "lanes", "feynman_topics": TOPICS}))
    env = {"LIMITLESS_STATE": str(st), "LIMITLESS_CONFIG": str(cfg), "LIMITLESS_RAW_IN_PROMPT": "0"}
    item = st / "lanes" / "done" / "synthetic-parser.md"
    item.parent.mkdir(parents=True)
    item.write_text("synthetic body that is never read\n")
    os.utime(item, (NOW - 3600, NOW - 3600))
    reader = StateReader(st)
    wake = explain_back.wake_at(jobs_runner.events(reader, env=env), NOW)

    print("# wake brief (bin/limitless-brief): its last lines")
    line = feynman.for_event(feynman.WAKE, wake, st, env)
    print(brief_post.finalize("Good morning. (synthetic brief body)", None, NOW, feynman=line))

    print("# state card, first trough turn after work landed: its last two lines")
    h = card.make_pre_llm_call(env=env, clock=lambda: NOW, today=lambda: TODAY, bands=TROUGH)
    print("\n".join(h(session_id="s", user_message="hi")["context"].splitlines()[-2:]))
    print("# state card in a peak: no Feynman line")
    h = card.make_pre_llm_call(env=env, clock=lambda: NOW, today=lambda: TODAY)
    print(any(ln.startswith(feynman.PREFIX) for ln in h(session_id="s", user_message="hi")["context"].splitlines()))

    print("# MIQ push at the wind-down event (jobs_runner.body)")
    night = feynman.for_event(feynman.BEDTIME, NOW + 12 * 3600, st, env)
    print(jobs_runner.body(jobs.MIQ, feynman_line=night))

    print("# an answer with a gap, through limitless_capture")
    tool("limitless_capture", {"text": ANSWER, "kind": "feynman"}, env, NOW)

    print("# the next wake: the gap comes back as the relearn prompt")
    print(feynman.for_event(feynman.WAKE, wake + DAY, st, env))
    print("# read back, a day later")
    tool("limitless_feynman", {}, env, NOW + DAY)
    tool("limitless_feynman", {}, dict(env, LIMITLESS_RAW_IN_PROMPT="1"), NOW + DAY)
