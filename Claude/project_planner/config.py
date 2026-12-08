"""Local settings (API key, model) stored in data/config.json - never committed."""
import json
import os

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
PATH = os.path.join(DATA_DIR, "config.json")


def load() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get(key, default=None):
    return load().get(key, default)


def save(values: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    cur = load()
    cur.update({k: v for k, v in values.items() if v is not None})
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
