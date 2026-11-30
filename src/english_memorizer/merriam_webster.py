"""Credentials and readable local records for Merriam-Webster."""

import json
import os
from pathlib import Path

from .dataset import DATA, ROOT, atomic_text, shard_paths, shards

DEFAULT_CONFIG = ROOT / "config" / "merriam-webster.json"
# Backup copy in the private asset repository, used when no local config exists.
PRIVATE_CONFIG = DATA / "merriam-webster" / "keys.json"
CREDENTIALS = {
    "collegiate": ("dictionary_key", "MW_DICTIONARY_KEY"),
    "thesaurus": ("thesaurus_key", "MW_THESAURUS_KEY"),
}
MIGRATE = "Run `./memo mw-migrate` to make the existing data readable."


def config_path():
    if os.environ.get("MEMO_MW_KEYS"):
        return Path(os.environ["MEMO_MW_KEYS"]).expanduser()
    if not DEFAULT_CONFIG.is_file() and PRIVATE_CONFIG.is_file():
        return PRIVATE_CONFIG
    return DEFAULT_CONFIG


def api_keys(providers, path=None):
    """Read just the keys needed for this request or legacy migration."""
    explicit = path is not None
    path = Path(path).expanduser() if explicit else config_path()
    values = {provider: None if explicit else os.environ.get(CREDENTIALS[provider][1])
              for provider in providers}
    if not all(values.values()):
        if explicit or path.is_file():
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                raise ValueError(f"{path} is not valid JSON") from None
            if not isinstance(stored, dict):
                raise ValueError(f"{path} must contain a JSON object")
            for provider in values:
                if not values[provider]:
                    values[provider] = stored.get(CREDENTIALS[provider][0])
    for provider, value in values.items():
        field, env = CREDENTIALS[provider]
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{field} in {path} must be a string")
        value = value.strip() if value else ""
        if not value or value.upper().startswith("YOUR-"):
            raise ValueError(f"Set {env} or fill in {field} in {path}")
        values[provider] = value
    return values


def directory(data):
    return data / "merriam-webster"


def require_checkout(data):
    if data.resolve() == DATA.resolve() and not (directory(data) / ".git").exists():
        raise ValueError("Initialize the private Merriam-Webster checkout with "
                         "`git submodule update --init -- data/English/merriam-webster`. "
                         "If the old local directory exists, follow the migration guide first.")


def legacy_paths(data):
    return (shard_paths(directory(data), ".enc"),
            shard_paths(data / "local" / "curated", ".json"))


def curated(data):
    if any(legacy_paths(data)):
        raise ValueError(f"Legacy Merriam-Webster shards are present. {MIGRATE}")
    return shards(directory(data))


def write_curated(path, records):
    atomic_text(path, json.dumps(records, ensure_ascii=False, allow_nan=False, indent=2,
                                 sort_keys=True) + "\n")
