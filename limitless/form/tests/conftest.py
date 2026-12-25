# The repo root is itself a package (the Hermes plugin), so pytest's package walk would name these tests
# limitless.limitless.form... and import the wrong `limitless`. This folder has no __init__.py; put the repo root first.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
