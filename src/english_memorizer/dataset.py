"""Pinned GRE inputs and word-keyed UTF-8 JSON shards."""

import csv
import fcntl
import hashlib
import io
import json
import os
import ssl
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "English"
REVISION = "884595b47c9f88994d69c5096da907f7855f275a"
UPSTREAM = f"https://raw.githubusercontent.com/LER0ever/GRE-CN/{REVISION}/"
SOURCES = {
    "gre3000": "L-GRE-词汇/L-GRE-再要你命3000/L-GRE-再要你命3000顺序版/L-GRE-再要你命3000.csv",
    "zhang": "L-GRE-词汇/L-GRE-Pre2012/L-GRE-词以类记/L-GRE-GRE词以类记-张红岩.csv",
    "magoosh": "L-GRE-词汇/L-GRE-Magoosh/L-GRE-MagooshFlashcard.csv",
}
REPAIRS = {
    935: ("The document clearly indicated", "ingratiate"),
    941: ("To say that Gandhi", "exonerate"),
}


def key(text):
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold()


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"Duplicate JSON key {name!r}")
        result[name] = value
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def atomic_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".tmp-", delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def atomic_text(path, content):
    atomic_bytes(path, content.encode("utf-8"))


def https_context():
    """Verified TLS context that also works with python.org builds on macOS.

    Those builds ship without a CA bundle until "Install Certificates.command"
    is run. When Python has no usable default bundle, fall back to the system
    bundle macOS (and most Linux distributions) provide. Verification stays on.
    """
    context = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return context
    if paths.cafile and os.path.isfile(paths.cafile):
        return context
    if paths.capath and os.path.isdir(paths.capath) and any(os.scandir(paths.capath)):
        return context
    for bundle in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.isfile(bundle):
            context.load_verify_locations(cafile=bundle)
            break
    return context


def network_error(exc):
    """Readable reason for a failed download, with the macOS certificate fix."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ("TLS certificate verification failed. With the python.org installer on macOS, run "
                "'/Applications/Python 3.x/Install Certificates.command' or set SSL_CERT_FILE")
    return type(exc).__name__


def bucket(word):
    return word[0] if word[0] in "abcdefghijklmnopqrstuvwxyz" else "_"


@contextmanager
def write_lock(data):
    path = data / "local" / ".write.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_shard(path, words):
    lines = [f"  {dump(word)}: {dump(record)}" for word, record in sorted(words.items())]
    atomic_text(path, "{\n" + ",\n".join(lines) + "\n}\n")


def shard_paths(directory, suffix):
    # Skip hidden files: macOS Finder writes .DS_Store, and copies made with
    # macOS tar/zip or onto non-APFS volumes add AppleDouble "._a.json" files.
    return [path for path in sorted(directory.glob("*" + suffix)) if not path.name.startswith(".")]


def merge_shards(items):
    result = {}
    for path, words in items:
        if not isinstance(words, dict):
            raise ValueError(f"Expected a JSON object in {path}")
        for word, record in words.items():
            if not word or word != key(word) or path.stem != bucket(word) or word in result:
                raise ValueError(f"Invalid or duplicate word {word!r} in {path}")
            if not isinstance(record, dict):
                raise ValueError(f"Expected an object for {word!r} in {path}")
            result[word] = record
    return result


def shards(directory):
    return merge_shards((path, load(path)) for path in shard_paths(directory, ".json"))


def read_sources(source_dir):
    words = {}
    evidence = defaultdict(dict)
    manifest = {}
    for source, upstream in SOURCES.items():
        if source_dir is None:
            try:
                with urlopen(UPSTREAM + quote(upstream), timeout=35, context=https_context()) as response:
                    raw = response.read()
            except (OSError, ValueError) as exc:
                raise ValueError(f"Download of {source} failed ({network_error(exc)}). "
                                 "Use seed --from-dir with downloaded CSV files.") from None
        else:
            raw = (source_dir / Path(upstream).name).read_bytes()

        expected_width = {"gre3000": 3, "zhang": 4, "magoosh": 6}[source]
        parsed = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        count = 0
        headwords = set()
        for row_number, row in enumerate(parsed, 1):
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(row) != expected_width:
                raise ValueError(f"{source} record {row_number}: unexpected column count")
            if source == "zhang":
                if row_number <= 2:
                    continue
                if row[0] != str(row_number - 2):
                    raise ValueError(f"{source} record {row_number}: unexpected record ID")
                spelling = row[1]
                details = {"gloss": row[2], "list": row[3]}
            elif source == "magoosh":
                spelling = row[0]
                if row_number in REPAIRS:
                    prefix, repaired = REPAIRS[row_number]
                    if not spelling.startswith(prefix) or repaired not in row[2].casefold():
                        raise ValueError(f"{source} record {row_number}: headword repair needs review")
                    spelling = repaired
                details = {"gloss": row[1], "example": row[2]}
            else:
                spelling = row[0]
                details = {"gloss": row[1], "english_hint": row[2]}
            word = key(spelling)
            if not word or len(word) > 60 or len(word.split()) > 7:
                raise ValueError(f"{source} record {row_number}: unexpected headword {spelling!r}")
            record = words.setdefault(word, {
                "spellings": [], "sources": {}, "meanings": [], "pronunciations": [],
                "relations": [], "comments": "",
            })
            if spelling not in record["spellings"]:
                record["spellings"].append(spelling)
            record["sources"].setdefault(source, []).append(row_number)
            evidence[word][f"{source}:{row_number}"] = details
            count += 1
            headwords.add(word)
        manifest[source] = {
            "path": upstream, "sha256": hashlib.sha256(raw).hexdigest(),
            "records": count, "headwords": len(headwords),
        }
    return words, evidence, {"revision": REVISION, "words": len(words), "sources": manifest}


def seed(data, source_dir):
    words, evidence, manifest = read_sources(source_dir)
    existing = shards(data / "words")
    if existing:
        if words.keys() != existing.keys():
            raise ValueError("Existing headwords differ from the pinned union")
        for word, record in existing.items():
            if record["sources"] != words[word]["sources"]:
                raise ValueError(f"Existing source references differ for {word!r}")
    if (data / "sources.json").exists() and load(data / "sources.json") != manifest:
        raise ValueError("Source inputs differ from the recorded manifest")
    if not existing:
        grouped = defaultdict(dict)
        for word, record in words.items():
            grouped[bucket(word)][word] = record
        for letter, group in grouped.items():
            write_shard(data / "words" / f"{letter}.json", group)
    atomic_text(data / "sources.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    grouped = defaultdict(dict)
    for word, record in evidence.items():
        grouped[bucket(word)][word] = record
    for letter, group in grouped.items():
        write_shard(data / "local" / "evidence" / f"{letter}.json", group)
    return manifest
