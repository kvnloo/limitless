"""Runs the Form app's tests (limitless/form/tests) in the repo's stdlib suite. The tests that need the vision
stack or FastAPI skip themselves when those are not installed, so CI covers the store, the Limitless export,
the library and the YouTube rules; ``pytest limitless/form`` on the Studio covers everything."""
import hermetic_env  # noqa: F401  (first import: isolates HOME, see tests/hermetic_env.py)
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FORM_TESTS = os.path.join(ROOT, "limitless", "form", "tests")
sys.path.insert(0, ROOT)


def load_tests(loader, tests, pattern):
    # A fresh loader: on older 3.12 (CI's 3.12.3 fails, 3.12.16 passes), discover() on the shared loader keeps FORM_TESTS as its top-level dir and the
    # outer discovery then fails on the next file in tests/ ("Path must be within the project").
    tests.addTests(unittest.TestLoader().discover(FORM_TESTS, top_level_dir=FORM_TESTS))
    return tests
