"""Pinned GRE inputs and word-keyed UTF-8 JSON shards."""

import csv
import fcntl
import hashlib
import io
import json
import os
import re
import ssl
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from urllib.request import Request, urlopen

from . import anki

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "English"
REVISION = "884595b47c9f88994d69c5096da907f7855f275a"
UPSTREAM = f"https://raw.githubusercontent.com/LER0ever/GRE-CN/{REVISION}/"
SOURCES = {
    "gre3000": "L-GRE-词汇/L-GRE-再要你命3000/L-GRE-再要你命3000顺序版/L-GRE-再要你命3000.csv",
    "zhang": "L-GRE-词汇/L-GRE-Pre2012/L-GRE-词以类记/L-GRE-GRE词以类记-张红岩.csv",
    "magoosh": "L-GRE-词汇/L-GRE-Magoosh/L-GRE-MagooshFlashcard.csv",
    "fojiao": "L-GRE-词汇/L-GRE-佛脚词汇/L-GRE-佛脚词汇/L-GRE-佛脚词表.csv",
}
XATTA_REVISION = "6488a7d4c55d6d185be7da719a6297084a48b889"
XATTA_UPSTREAM = f"https://raw.githubusercontent.com/Xatta-Trone/gre-words-collection/{XATTA_REVISION}/"
XATTA_FILES = {
    "xatta_gregmat": "001 GregMat960.csv",
    "xatta_prepscholar": "002 Prepscholar357.csv",
    "xatta_magoosh_basic": "003 Magoosh_Basic-352.csv",
    "xatta_magoosh_common": "004 Magoosh_Common-309.csv",
    "xatta_magoosh_advanced": "005 Magoosh_Advanced-367.csv",
    "xatta_powerscore": "005 PowerscoreRepeatOffenders-699.csv",
    "xatta_barrons333": "006 Barrons-333.csv",
    "xatta_greenlight": "007 Greenlight-Vocab-List-Basic-500.csv",
    "xatta_magoosh1000": "008 Magoosh-1000.csv",
    "xatta_gre3000": "009 GRE 3000+.csv",
    "xatta_5000_gre": "010 5000 GRE Words.csv",
    "xatta_5000": "011 5000-words.csv",
    "xatta_vocabulary1000": "012 The Vocabulary.com Top 1000\ufeff.csv",
    "xatta_manhattan": "013 Manhattan-Prep-1000-GRE-Words-Definitions.csv",
    "xatta_gre4700": "014 GRE Word list 4700.csv",
    "xatta_combined": "combined.csv",
}
# combined.csv turns two phrasal spellings in the individual list into
# hyphenated keys. Keep their references under the underlying headword.
XATTA_COMBINED_REPAIRS = {"inasmuch-as": "inasmuch as", "pass-off": "pass off"}
BARRONS_QUIZ_REPO = "SumoSumir/Barron-GRE-Word-Quiz"
BARRONS_QUIZ_REVISION = "3553f08169c1b750e72cd0a09c060a4896f8c501"
BARRONS_QUIZ_FILENAME = "Barron_csv_fileFull.csv"
REPAIRS = {
    935: ("The document clearly indicated", "ingratiate"),
    941: ("To say that Gandhi", "exonerate"),
}


def setting(name, default=None):
    """Read the VOCAB_<name> environment variable."""
    return os.environ.get("VOCAB_" + name) or default


def key(text):
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold()


def plain(text):
    """Drop diacritics: Merriam-Webster ids and stems spell blasé as blase."""
    return unicodedata.normalize(
        "NFC", "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)))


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


@cache
def https_context():
    """Verified TLS context that also works with python.org builds on macOS.

    Those builds ship without a CA bundle until "Install Certificates.command"
    is run. When Python has no usable default bundle, fall back to the system
    bundle macOS (and most Linux distributions) provide. Verification stays on.
    The context is shared: building one per request grows memory by about
    0.6 MB each time, which adds up over a daily batch.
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


def csv_rows(raw, encoding="utf-8-sig"):
    return enumerate(csv.reader(io.StringIO(raw.decode(encoding), newline=""), strict=True), 1)


def gre_cn_rows(source, raw):
    expected_width = {"gre3000": 3, "zhang": 4, "magoosh": 6, "fojiao": 3}[source]
    encoding = "gb18030" if source == "fojiao" else "utf-8-sig"
    group = None
    for number, row in csv_rows(raw, encoding):
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) != expected_width:
            raise ValueError(f"{source} record {number}: unexpected column count")
        if source == "zhang":
            if number <= 2:
                continue
            if row[0] != str(number - 2):
                raise ValueError(f"{source} record {number}: unexpected record ID")
            spelling = row[1]
            details = {"gloss": row[2], "list": row[3]}
        elif source == "magoosh":
            spelling = row[0]
            if number in REPAIRS:
                prefix, repaired = REPAIRS[number]
                if not spelling.startswith(prefix) or repaired not in row[2].casefold():
                    raise ValueError(f"{source} record {number}: headword repair needs review")
                spelling = repaired
            details = {"gloss": row[1], "example": row[2]}
        elif source == "fojiao":
            if number == 1 and row == ["单词", "词性", "释义"]:
                continue
            if not any(row[1:]):
                if re.fullmatch(r"List\d+-\d+自主背诵", row[0]):
                    continue
                if not re.fullmatch(r"List\d+", row[0]):
                    raise ValueError(f"{source} record {number}: unexpected group marker")
                group = row[0]
                continue
            spelling = row[0].strip()
            details = {"gloss": " ".join(part.strip() for part in row[1:] if part.strip()), "list": group}
        else:
            spelling = row[0]
            details = {"gloss": row[1], "english_hint": row[2]}
        yield number, spelling, details


def xatta_rows(source, raw):
    for number, row in csv_rows(raw):
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) != 1:
            raise ValueError(f"{source} record {number}: expected one headword column")
        original = row[0].strip()
        spelling = original
        if source == "xatta_combined":
            spelling = XATTA_COMBINED_REPAIRS.get(original, original)
        elif source == "xatta_gre4700":
            spelling = spelling.replace("_", " ")
            spelling = spelling.replace("\\'e", "é")
        match = re.fullmatch(r"([^()]+)\(([^()]+)\)", spelling)
        forms = match.groups() if match else (spelling,)
        details = {"headword_only": True}
        if forms != (original,):
            details["original_headword"] = original
        for form in forms:
            yield number, form.strip(), details


def barrons_quiz_rows(raw):
    def finalize(number, original, chunks):
        spelling = original.removesuffix(":").replace("_", " ")
        for escaped, restored in ((r"\'e", "é"), (r"\c{c}", "ç"), (r"\^e", "ê")):
            spelling = spelling.replace(escaped, restored)
        match = re.fullmatch(r"([^()]+)\(([^()]+)\)", spelling)
        forms = (match[1], *match[2].split(",")) if match else (spelling,)
        details = {"gloss": " ".join(" ".join(chunks).split())}
        if forms != (original,):
            details["original_headword"] = original
        for form in forms:
            yield number, form.strip(), details

    entry = None
    for number, row in csv_rows(raw):
        if not row or not any(cell.strip() for cell in row):
            continue
        if not 2 <= len(row) <= 4:
            raise ValueError(f"Barron's quiz record {number}: unexpected column count")
        spelling = row[0].strip()
        glosses = [cell.strip() for cell in row[1:] if cell.strip()]
        if len(glosses) != 1:
            raise ValueError(f"Barron's quiz record {number}: expected one gloss")
        gloss = glosses[0]
        if spelling or re.fullmatch(r"Barron GRE word list - [A-Z]", gloss):
            if entry is not None:
                yield from finalize(*entry)
            entry = (number, spelling, [gloss]) if spelling else None
        elif entry is None:
            raise ValueError(f"Barron's quiz record {number}: gloss continuation has no headword")
        else:
            entry[2].append(gloss)
    if entry is not None:
        yield from finalize(*entry)


def source_refs(record):
    return {f"{source}:{row}" for source, rows in record["sources"].items() for row in rows}


def wordlist_refs(record):
    return {f"{source}:{row}" for source, rows in record["sources"].items()
            if source in XATTA_FILES for row in rows}


def read_sources(source_dir, manifest_path=None):
    words = {}
    evidence = defaultdict(dict)
    manifest = {}
    pinned = load(manifest_path)["sources"] if manifest_path is not None and manifest_path.exists() else {}

    def fetch(url):
        request = Request(url, headers={"User-Agent": "Agentic-Vocabulary-Builder/1.0"})
        try:
            with urlopen(request, timeout=35, context=https_context()) as response:
                return response.read()
        except (OSError, ValueError) as exc:
            # Anki's temporary download URL contains a token.
            raise ValueError(f"Source download failed ({network_error(exc)}). "
                             "Use seed --from-dir with local inputs.") from None

    def load_input(local_path, url):
        return (source_dir / local_path).read_bytes() if source_dir is not None else fetch(url)

    def add(source, rows, raw, metadata):
        digest = hashlib.sha256(raw).hexdigest()
        if source in pinned and pinned[source]["sha256"] != digest:
            raise ValueError(f"{source}: checksum differs from the pinned source")
        refs = set()
        headwords = set()
        for ident, spelling, details in rows:
            word = key(spelling)
            if (not word or len(word) > 60 or len(word.split()) > 7
                    or any(not (char.isalpha() or char in " .-'’/") for char in word)):
                raise ValueError(f"{source} record {ident}: unexpected headword {spelling!r}")
            record = words.setdefault(word, {
                "spellings": [], "sources": {}, "meanings": [], "pronunciations": [],
                "relations": [], "comments": "",
            })
            if spelling not in record["spellings"]:
                record["spellings"].append(spelling)
            refs_for_word = record["sources"].setdefault(source, [])
            if ident not in refs_for_word:
                refs_for_word.append(ident)
            evidence[word][f"{source}:{ident}"] = details
            refs.add(ident)
            headwords.add(word)
        manifest[source] = {**metadata, "sha256": digest, "records": len(refs), "headwords": len(headwords)}

    for source, path in SOURCES.items():
        raw = load_input(Path(path).name, UPSTREAM + quote(path))
        add(source, gre_cn_rows(source, raw), raw, {"path": path})

    for source, name in XATTA_FILES.items():
        path = f"word-list/{name}"
        raw = load_input(path, XATTA_UPSTREAM + quote(path))
        add(source, xatta_rows(source, raw), raw, {
            "path": path, "revision": XATTA_REVISION,
            "upstream": "https://github.com/Xatta-Trone/gre-words-collection",
        })

    package = ((source_dir / anki.DECK_FILENAME).read_bytes()
               if source_dir is not None else anki.download_deck(fetch))
    collection = anki.collection_bytes(package)
    add("barrons_anki", anki.rows(collection), collection, {
        "path": anki.COLLECTION, "package": anki.DECK_FILENAME, "upstream": anki.DECK_URL,
    })

    raw = load_input(BARRONS_QUIZ_FILENAME,
                     f"https://raw.githubusercontent.com/{BARRONS_QUIZ_REPO}/"
                     f"{BARRONS_QUIZ_REVISION}/{BARRONS_QUIZ_FILENAME}")
    add("barrons_quiz", barrons_quiz_rows(raw), raw, {
        "path": BARRONS_QUIZ_FILENAME, "revision": BARRONS_QUIZ_REVISION,
        "upstream": f"https://github.com/{BARRONS_QUIZ_REPO}",
    })

    return words, evidence, {"revision": REVISION, "words": len(words), "sources": manifest}


def seed(data, source_dir):
    manifest_path = data / "sources.json"
    words, evidence, manifest = read_sources(source_dir, manifest_path)
    existing = shards(data / "words")
    if manifest_path.exists():
        previous = load(manifest_path)
        old_sources = previous["sources"]
        if (previous["revision"] != manifest["revision"]
                or any(manifest["sources"].get(source) != entry for source, entry in old_sources.items())):
            raise ValueError("Source inputs differ from the recorded manifest")
        old_words = sum(any(source in old_sources for source in record["sources"]) for record in words.values())
        if old_words != previous["words"]:
            raise ValueError("The prior source union no longer matches its manifest")
    else:
        old_sources = {}

    for word, record in existing.items():
        if word not in words:
            raise ValueError(f"Existing headword {word!r} is missing from the source union")
        updated = words[word]
        existing_refs = record["sources"]
        if (any(updated["sources"].get(source) != refs for source, refs in existing_refs.items())
                or any(source not in existing_refs for source in updated["sources"] if source in old_sources)):
            raise ValueError(f"Existing source references differ for {word!r}")
        words[word] = {**updated, **record, "sources": updated["sources"],
                       "spellings": list(dict.fromkeys([*record["spellings"], *updated["spellings"]]))}

    grouped = defaultdict(dict)
    for word, record in words.items():
        grouped[bucket(word)][word] = record
    for letter, group in grouped.items():
        path = data / "words" / f"{letter}.json"
        if any(existing.get(word) != record for word, record in group.items()):
            write_shard(path, group)

    grouped = defaultdict(dict)
    for word, record in evidence.items():
        grouped[bucket(word)][word] = record
    for letter, group in grouped.items():
        write_shard(data / "local" / "evidence" / f"{letter}.json", group)
    atomic_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest
