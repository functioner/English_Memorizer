"""Merriam-Webster credentials and encryption of Merriam-Webster-derived data.

Merriam-Webster responses and the curated entries built from them must stay
private, so they are stored encrypted with a key derived from the learner's two
Merriam-Webster API keys.  Only the Python standard library is used, so the same
code runs on Linux and macOS without extra packages:

* key derivation: HKDF-SHA256 over both API keys (RFC 5869);
* confidentiality: HMAC-SHA256 in counter mode as the keystream (NIST SP 800-108
  style PRF counter mode), XORed with the zlib-compressed plaintext;
* integrity: HMAC-SHA256 over the header, the associated context, and the
  ciphertext (encrypt-then-MAC), checked before decryption.

Each blob is ``MAGIC | key id (8) | nonce (16) | ciphertext | tag (32)``.  The key
id lets the tool say "encrypted with different keys" instead of "corrupted".
"""

import hashlib
import hmac
import json
import os
import secrets
import zlib
from collections import namedtuple
from pathlib import Path

from .dataset import ROOT, atomic_bytes, dump, merge_shards, shard_paths, unique_object

MAGIC = b"EMMW1"
KEY_ID_SIZE, NONCE_SIZE, TAG_SIZE = 8, 16, 32
HEADER_SIZE = len(MAGIC) + KEY_ID_SIZE + NONCE_SIZE
DEFAULT_CONFIG = ROOT / "config" / "merriam-webster.json"
PLACEHOLDER_PREFIX = "YOUR-"


class MWKeys(namedtuple("MWKeys", "dictionary thesaurus")):
    __slots__ = ()

    def __repr__(self):  # never echo secrets into logs or tracebacks
        return "MWKeys(<redacted>)"

    def key_for(self, provider):
        return self.dictionary if provider == "collegiate" else self.thesaurus


def config_path():
    return Path(os.environ.get("MEMO_MW_KEYS", DEFAULT_CONFIG)).expanduser()


def load_keys(required=False, path=None):
    """Return MWKeys from the environment or the ignored config file.

    ``MW_DICTIONARY_KEY`` and ``MW_THESAURUS_KEY`` override the file values unless
    an explicit ``path`` is given (used for previous keys when re-encrypting).
    Both keys are needed because together they derive the data encryption key.
    """
    explicit = path is not None
    path = Path(path).expanduser() if explicit else config_path()
    if explicit and not path.is_file():
        raise ValueError(f"Key file {path} not found")
    stored = {}
    if path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raise ValueError(f"{path} is not valid JSON") from None
        if not isinstance(stored, dict):
            raise ValueError(f"{path} must contain a JSON object")
    values = {}
    for field, env in (("dictionary_key", "MW_DICTIONARY_KEY"), ("thesaurus_key", "MW_THESAURUS_KEY")):
        value = (None if explicit else os.environ.get(env)) or stored.get(field) or ""
        if not isinstance(value, str):
            raise ValueError(f"{field} in {path} must be a string")
        value = value.strip()
        if value.upper().startswith(PLACEHOLDER_PREFIX):
            raise ValueError(f"Replace the placeholder {field} in {path} with your own key")
        values[field] = value
    if all(values.values()):
        return MWKeys(values["dictionary_key"], values["thesaurus_key"])
    if required:
        raise ValueError(
            f"Merriam-Webster keys are required. Copy config/merriam-webster.example.json to {path} "
            "and fill in both keys, or set MW_DICTIONARY_KEY and MW_THESAURUS_KEY. "
            "The same keys decrypt the stored Merriam-Webster data."
        )
    return None


def _hkdf(keys, info, length=32):
    ikm = json.dumps([keys.dictionary, keys.thesaurus]).encode()
    prk = hmac.new(b"english-memorizer/merriam-webster/v1", ikm, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


_DERIVED = {}


def _derived(keys):
    if keys not in _DERIVED:
        _DERIVED.clear()
        _DERIVED[keys] = (_hkdf(keys, b"encrypt"), _hkdf(keys, b"authenticate"),
                          _hkdf(keys, b"key id", KEY_ID_SIZE))
    return _DERIVED[keys]


def _keystream(key, nonce, length):
    blocks = (length + 31) // 32
    return b"".join(hmac.digest(key, nonce + i.to_bytes(8, "big"), "sha256")
                    for i in range(blocks))[:length]


def _xor(data, stream):
    if not data:
        return b""
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(len(data), "big")


def is_encrypted(blob):
    return isinstance(blob, (bytes, bytearray, memoryview)) and bytes(blob[:len(MAGIC)]) == MAGIC


def encrypt(keys, plaintext, context):
    """Encrypt bytes; ``context`` (bytes) binds the blob to where it is stored."""
    enc_key, mac_key, key_id = _derived(keys)
    nonce = secrets.token_bytes(NONCE_SIZE)
    header = MAGIC + key_id + nonce
    packed = zlib.compress(plaintext, 6)
    ciphertext = _xor(packed, _keystream(enc_key, nonce, len(packed)))
    tag = hmac.new(mac_key, header + len(context).to_bytes(4, "big") + context + ciphertext,
                   hashlib.sha256).digest()
    return header + ciphertext + tag


def decrypt(keys, blob, context):
    blob = bytes(blob)
    if not is_encrypted(blob) or len(blob) < HEADER_SIZE + TAG_SIZE:
        raise ValueError("Not an encrypted Merriam-Webster record")
    enc_key, mac_key, key_id = _derived(keys)
    header, ciphertext, tag = blob[:HEADER_SIZE], blob[HEADER_SIZE:-TAG_SIZE], blob[-TAG_SIZE:]
    if header[len(MAGIC):len(MAGIC) + KEY_ID_SIZE] != key_id:
        raise ValueError(
            "Merriam-Webster data was encrypted with different keys. Configure the keys used "
            "to create it, or re-encrypt with `./memo mw-encrypt --from-keys OLD_KEYS.json`."
        )
    expected = hmac.new(mac_key, header + len(context).to_bytes(4, "big") + context + ciphertext,
                        hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Encrypted Merriam-Webster data failed its integrity check")
    nonce = header[-NONCE_SIZE:]
    return zlib.decompress(_xor(ciphertext, _keystream(enc_key, nonce, len(ciphertext))))


def key_id(keys):
    return _derived(keys)[2]


def blob_key_id(blob):
    return bytes(blob[len(MAGIC):len(MAGIC) + KEY_ID_SIZE])


# Curated Merriam-Webster entries: one local encrypted shard per initial letter.
MW_SUBDIR = "merriam-webster"
SUFFIX = ".enc"
LEGACY_SUBDIR = ("local", "curated")


def mw_dir(data):
    return data / MW_SUBDIR


def has_encrypted_data(data):
    return bool(shard_paths(mw_dir(data), SUFFIX))


def legacy_shards(data):
    return shard_paths(data.joinpath(*LEGACY_SUBDIR), ".json")


def shard_context(letter):
    return f"curated/{letter}".encode()


def study_context(word):
    return f"study/{word}".encode()


def target_digest(keys, word):
    # A keyed index supports reverse lookup without storing licensed target terms.
    return hmac.digest(_hkdf(keys, b"study graph"), word.encode("utf-8"), "sha256")


def read_mw_shard(data, letter, keys):
    path = mw_dir(data) / f"{letter}{SUFFIX}"
    if not path.exists():
        return {}
    try:
        text = decrypt(keys, path.read_bytes(), shard_context(letter)).decode("utf-8")
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    return json.loads(text, object_pairs_hook=unique_object)


def write_mw_shard(data, letter, words, keys):
    lines = [f"  {dump(word)}: {dump(record)}" for word, record in sorted(words.items())]
    text = "{\n" + ",\n".join(lines) + "\n}\n"
    atomic_bytes(mw_dir(data) / f"{letter}{SUFFIX}", encrypt(keys, text.encode("utf-8"), shard_context(letter)))


def mw_shards(data, keys):
    if legacy_shards(data):
        raise ValueError("Plaintext Merriam-Webster data found in local/curated. "
                         "Run `./memo mw-encrypt` to encrypt it.")
    if keys is None:
        return {}
    return merge_shards((path, read_mw_shard(data, path.stem, keys))
                        for path in shard_paths(mw_dir(data), SUFFIX))
