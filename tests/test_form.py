"""Runs the Form app's tests (limitless/form/tests) in the repo's stdlib suite. The tests that need the vision
stack or FastAPI skip themselves when those are not installed, so CI covers the store, the Limitless export,
the library and the YouTube rules; ``pytest limitless/form`` on the Studio covers everything."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FORM_TESTS = os.path.join(ROOT, "limitless", "form", "tests")
sys.path.insert(0, ROOT)


def load_tests(loader, tests, pattern):
    tests.addTests(loader.discover(FORM_TESTS, top_level_dir=FORM_TESTS))
    return tests
