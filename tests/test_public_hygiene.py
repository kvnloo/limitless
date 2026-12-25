"""The repo is public: no personal data, private paths, hostnames or secrets in any tracked file."""
from hermetic_env import child_env  # first import: isolates HOME, see tests/hermetic_env.py
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAD = [
    # Built at runtime so this file holds no literal private path (the scanner would flag it).
    ("/mnt/" + "zer0" + "models|/home/" + "kvn|/Users/" + "kvn", "private path"),
    (r"\b\d{8,10}:[A-Za-z0-9_-]{30,}", "telegram bot token"),
    (r"(?i)\b(api[_-]?key|secret|password)\s*[:=]\s*['\"][^'\"]{8,}", "credential"),
    (r"\b100\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "tailnet address"),
    (r"(?i)\.ts\.net\b", "tailnet hostname"),
    (r"(?i)\bchat_id\s*[:=]\s*-?\d{5,}", "chat id"),
    (r"\b(R5CY|RFCTA)[0-9A-Z]{5,}", "device serial"),
]


def tracked():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, env=child_env()).stdout.split()
    return [ROOT / p for p in out if p != "tests/test_public_hygiene.py"]


# Build/deploy config by exact file name; only the public recipe seed and the example health packages have
# path-specific exceptions: anywhere else a health.json could be somebody's health data.
CONFIG_JSON = {"package.json", "vercel.json", "app.json", "tsconfig.json"}   # app.json: Expo app config
PUBLIC_RECIPE_SEED = Path("limitless/meal_recipes.json")
EXAMPLE_PACKAGES = Path("examples/health")
PACKAGE_JSON = {"plugin.json", "health.json", "recipe.json"}


def is_data_file(rel):
    if rel.name in CONFIG_JSON or rel == PUBLIC_RECIPE_SEED:
        return False
    if rel.name in PACKAGE_JSON and rel.parent.parent == EXAMPLE_PACKAGES:
        return False
    return (rel.suffix in {".db", ".sqlite", ".sqlite3", ".csv"}
            or (rel.suffix in {".jsonl", ".json"} and "fixtures" not in rel.parts))


class PublicHygiene(unittest.TestCase):
    def test_no_private_strings(self):
        hits = []
        for f in tracked():
            try:
                text = f.read_text(errors="ignore")
            except OSError:
                continue
            for pat, what in BAD:
                for m in re.finditer(pat, text):
                    hits.append(f"{f.relative_to(ROOT)}: {what}: {m.group(0)[:40]}")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_build_config_json_is_not_data(self):
        for rel in ("site/package.json", "site/vercel.json", "package.json", "apps/form/app.json", "apps/form/tsconfig.json",
                    "examples/health/sleep-regularity/health.json", "examples/health/sleep-regularity/recipe.json"):
            self.assertFalse(is_data_file(Path(rel)), rel)

    def test_other_json_outside_fixtures_is_data(self):
        for rel in ("site/state.json", "site/package-lock.json", "data/vercel.jsonl", "x.csv",
                    "data/meal_recipes.json", "limitless/meal_history.json", "health.json", "state/health.json",
                    "limitless/recipe.json", "examples/health/sleep-regularity/sleep.json"):
            self.assertTrue(is_data_file(Path(rel)), rel)
        self.assertFalse(is_data_file(Path("tests/fixtures/state.json")))
        self.assertFalse(is_data_file(PUBLIC_RECIPE_SEED))

    def test_no_data_files(self):
        data = [str(f.relative_to(ROOT)) for f in tracked()
                if is_data_file(f.relative_to(ROOT))]
        self.assertEqual(data, [])


if __name__ == "__main__":
    unittest.main()
