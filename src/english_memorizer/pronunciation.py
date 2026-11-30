"""Open IPA sources, links to human recordings, and optional on-demand audio."""

import gzip
import json
import re
import shutil
import subprocess
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen

from .dataset import atomic_bytes, bucket, https_context, key, shards, write_shard

WIKTIONARY = "https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz"
WIKTIONARY_INDEX = ("https://huggingface.co/datasets/Reza2kn/wiktionary-ipa-audio-en/resolve/"
                    "6fddef704d13100a74e908872e339ea22a8aaaa6/dataset.jsonl")
INDEX_NAME = "Wiktionary IPA + Audio EN"
IPA_REVISION = "972cd67dd5f96bc5660e28070cde26e3928abcd7"
IPA_REPO = "https://github.com/open-dict-data/ipa-dict"
IPA_FILES = {
    "en-gb": ("en_UK.txt", "Received Pronunciation", "GPL-3.0"),
    "en-us": ("en_US.txt", "General American", "MIT"),
}
DIALECT_TAGS = {
    "en-gb": {"uk", "gb", "british", "british english", "received pronunciation", "rp",
              "general british", "england", "scotland", "scottish", "wales", "welsh",
              "northern england", "southern england", "london", "cockney", "estuary english"},
    "en-us": {"us", "usa", "american", "american english", "general american",
              "united states", "united states english"},
}
LANGUAGE = re.compile(rb'"lang_code"\s*:\s*"en"')
SOUNDS = re.compile(rb'"sounds"\s*:')
NONSTANDARD = "und"


@contextmanager
def input_stream(path, url, compressed=False):
    if path is None:
        request = Request(url, headers={"User-Agent": "Agentic-Vocabulary-Builder/1.0"})
        stream = urlopen(request, timeout=90, context=https_context())
    else:
        stream = path.open("rb")
        compressed = path.suffix == ".gz"
    with stream:
        if compressed:
            with gzip.GzipFile(fileobj=stream) as unzipped:
                try:
                    yield unzipped
                except EOFError as exc:
                    raise ValueError("The Wiktionary gzip download ended early. Retry or use --wiktionary-file.") from exc
        else:
            yield stream


def clean_ipa(value):
    value = (value or "").strip()
    if value.startswith("/") and value.endswith("/") and value.count("/") == 2:
        return value[1:-1].strip()
    if value.startswith("[") and value.endswith("]") and value.count("[") == value.count("]") == 1:
        return value[1:-1].strip()
    return value


def tagged_dialects(labels):
    forms = {label.lower().replace("-", " ") for label in labels}
    return [dialect for dialect, terms in DIALECT_TAGS.items() if forms & terms]


def sound_dialect(labels, filename):
    tagged = tagged_dialects(labels)
    filename = (filename or "").casefold()
    prefix = re.match(r"en[-_](us|uk|gb)[-_ ]", filename)
    file_dialect = ("en-us" if prefix[1] == "us" else "en-gb") if prefix else None
    if file_dialect and (not tagged or file_dialect in tagged):
        return file_dialect
    if len(tagged) == 1 and not file_dialect:
        return tagged[0]
    return NONSTANDARD


def commons_audio(sound):
    filename = sound.get("audio")
    if not filename:
        return None, None
    for address in (sound.get("mp3_url"), sound.get("ogg_url")):
        if address:
            parsed = urlsplit(address)
            if (parsed.scheme, parsed.netloc) == ("https", "upload.wikimedia.org") and parsed.path.startswith(
                "/wikipedia/commons/"
            ):
                return address, "https://commons.wikimedia.org/wiki/File:" + quote(filename.replace(" ", "_"))
    return None, None


def pos_label(value):
    return {"adj": "adjective", "adv": "adverb", "prep": "preposition",
            "conj": "conjunction", "pron": "pronoun"}.get(value, value)


def wiktionary_entry(entry, word):
    source_url = "https://en.wiktionary.org/wiki/" + quote(entry["word"].replace(" ", "_"), safe="") + "#English"
    records = []
    for sound in entry.get("sounds", []):
        if sound.get("form") and key(sound["form"]) != word:
            continue
        labels = sound.get("tags", [])
        audio, audio_source = commons_audio(sound)
        ipa = clean_ipa(sound.get("audio-ipa") if audio and sound.get("audio-ipa") else sound.get("ipa"))
        if not ipa and not audio:
            continue
        record = {
            "ipa": ipa or None, "audio_url": audio, "labels": labels,
            "source": "Wiktionary", "source_url": source_url,
        }
        if sound.get("pos"):
            record["part_of_speech"] = pos_label(sound["pos"])
        if audio:
            record["audio_source_url"] = audio_source
            if ipa:
                record["audio_ipa_match"] = "explicit"
        dialects = ([sound_dialect(labels, sound.get("audio"))] if audio
                    else tagged_dialects(labels) or [NONSTANDARD])
        for dialect in dialects:
            variant = {**record, "dialect": dialect}
            if variant not in records:
                records.append(variant)

    # Audio and IPA are often separate templates. Only infer a match when the
    # dialect has a single transcription within this exact entry and form.
    by_dialect = defaultdict(set)
    for record in records:
        if record["ipa"]:
            by_dialect[record["dialect"]].add((record["ipa"], record.get("part_of_speech")))
    for record in records:
        if record["audio_url"] and not record["ipa"] and record["dialect"] != NONSTANDARD:
            candidates = by_dialect[record["dialect"]]
            if record.get("part_of_speech"):
                candidates = {(ipa, pos) for ipa, pos in candidates
                              if pos in (None, record["part_of_speech"])}
            if len({ipa for ipa, _ in candidates}) == 1:
                record["ipa"] = next(iter(candidates))[0]
                record["audio_ipa_match"] = "same-entry-unique-dialect"
    return records


def read_wiktionary(lines, targets):
    words = defaultdict(list)
    for line in lines:
        if not LANGUAGE.search(line) or not SOUNDS.search(line):
            continue
        entry = json.loads(line)
        if entry.get("lang_code") != "en" or key(entry.get("word", "")) not in targets:
            continue
        word = key(entry["word"])
        for record in wiktionary_entry(entry, word):
            if record not in words[word]:
                words[word].append(record)
    return words


def read_index(lines, targets):
    words = defaultdict(list)
    for line in lines:
        if not line.strip():
            continue
        item = json.loads(line)
        if item.get("lang_code") != "en" or (word := key(item.get("word", ""))) not in targets:
            continue
        address = item.get("audio_url", "")
        path = urlsplit(address).path
        parts = path.split("/")
        filename = unquote(parts[-2] if path.startswith("/wikipedia/commons/transcoded/") else parts[-1])
        audio, audio_source = commons_audio({"audio": filename, "mp3_url": address})
        base = {"source": "Wiktionary", "via": INDEX_NAME,
                "source_url": "https://en.wiktionary.org/wiki/" + quote(item["word"].replace(" ", "_"), safe="")}
        labels = item.get("ipa_tags", [])
        dialects = tagged_dialects(labels)
        ipa = clean_ipa(item.get("ipa"))
        audio_labels = item.get("audio_tags", [])
        dialect = sound_dialect(audio_labels, filename)
        paired = (audio and ipa and dialect in dialects
                  and item.get("ipa_audio_pairing") == "entry-level-dialect-tag-match")
        if audio:
            record = {**base, "dialect": dialect, "ipa": ipa if paired else None,
                      "audio_url": audio, "audio_source_url": audio_source, "labels": audio_labels}
            if paired:
                record["audio_ipa_match"] = "index-dialect-match"
            if record not in words[word]:
                words[word].append(record)
        if not ipa:
            continue
        for region in dialects or [NONSTANDARD]:
            if region == dialect and paired:
                continue
            record = {**base, "dialect": region, "ipa": ipa, "audio_url": None, "labels": labels}
            if record not in words[word]:
                words[word].append(record)
    return words


def remove_ambiguous_inferences(dialects):
    matches = defaultdict(set)
    for variants in dialects.values():
        for record in variants:
            if record.get("audio_url") and record.get("ipa"):
                matches[record["audio_url"]].add(record["ipa"])
    for variants in dialects.values():
        for record in variants:
            if (record.get("audio_ipa_match") in {"same-entry-unique-dialect", "index-dialect-match"}
                    and len(matches[record["audio_url"]]) > 1):
                record["ipa"] = None
                record.pop("audio_ipa_match")


def read_ipa_dict(lines, targets, dialect):
    name, label, license_name = IPA_FILES[dialect]
    source_url = f"{IPA_REPO}/blob/{IPA_REVISION}/data/{name}"
    for line in lines:
        form, separator, pronunciations = line.decode("utf-8").strip().partition("\t")
        word = key(form)
        if separator and word in targets:
            for value in pronunciations.split(","):
                if ipa := clean_ipa(value):
                    yield word, {
                        "dialect": dialect, "ipa": ipa, "audio_url": None, "labels": [label],
                        "source": "ipa-dict", "source_url": source_url, "license": license_name,
                    }


def import_open(data, words, *, wiktionary_file=None, ipa_dir=None, ipa_only=False, full=False):
    forms = {word: [word, *(form for form, rule in record.get("headword_forms", {}).items()
                           if rule["kind"] == "variant")] for word, record in words.items()}
    targets = {spelling for spellings in forms.values() for spelling in spellings}

    directory = data / "local" / "pronunciations"
    current = shards(directory)
    full = full or wiktionary_file is not None
    collected = defaultdict(lambda: defaultdict(list))
    for word in targets & current.keys():
        for dialect, variants in current[word].items():
            collected[word][dialect].extend(
                item for item in variants if item.get("source") != "ipa-dict"
                and (ipa_only or item.get("source") != "Wiktionary" or (not full and item.get("via") != INDEX_NAME))
            )

    if not ipa_only:
        url = WIKTIONARY if full else WIKTIONARY_INDEX
        read = read_wiktionary if full else read_index
        with input_stream(wiktionary_file, url, compressed=full) as stream:
            for word, records in read(stream, targets).items():
                for record in records:
                    collected[word][record["dialect"]].append(record)

    for dialects in collected.values():
        remove_ambiguous_inferences(dialects)

    for dialect, (name, _, _) in IPA_FILES.items():
        pending = {word for word in targets
                   if not any(record.get("ipa") and record["source"] == "Wiktionary"
                              for record in collected.get(word, {}).get(dialect, []))}
        url = f"https://raw.githubusercontent.com/open-dict-data/ipa-dict/{IPA_REVISION}/data/{name}"
        with input_stream(ipa_dir / name if ipa_dir else None, url) as stream:
            for word, record in read_ipa_dict(stream, pending, dialect):
                variants = collected[word][dialect]
                if record not in variants:
                    variants.append(record)

    groups = defaultdict(dict)
    for word, dialects in collected.items():
        record = {}
        for dialect, variants in dialects.items():
            recordings = {(item["source"], item.get("ipa"), item.get("part_of_speech"))
                          for item in variants if item.get("audio_url") and item.get("ipa")}
            for item in variants:
                if item.get("audio_url") or (
                    item["source"], item.get("ipa"), item.get("part_of_speech")
                ) not in recordings:
                    retained = record.setdefault(dialect, [])
                    if item not in retained:
                        retained.append(item)
        if record:
            groups[bucket(word)][word] = record

    # Rewrite only generated pronunciation data. Preserve other spelling keys
    # already present so a future reset of a headword decision can reuse them.
    for word in current.keys() - targets:
        groups[bucket(word)][word] = current[word]
    for letter in sorted(groups.keys() | {bucket(word) for word in current}):
        write_shard(directory / f"{letter}.json", groups.get(letter, {}))

    study_pronunciations = [
        [item for spelling in spellings for variants in collected.get(spelling, {}).values() for item in variants]
        for spellings in forms.values()
    ]
    paths = [path for path in directory.glob("*.json") if not path.name.startswith(".")]
    return {
        "headwords": len(words),
        "with_british_ipa": sum(any(r.get("ipa") and r["dialect"] == "en-gb" for r in entry)
                                for entry in study_pronunciations),
        "with_american_ipa": sum(any(r.get("ipa") and r["dialect"] == "en-us" for r in entry)
                                 for entry in study_pronunciations),
        "with_human_audio": sum(any(r.get("audio_url") for r in entry) for entry in study_pronunciations),
        "files": len(paths),
        "bytes": sum(path.stat().st_size for path in paths),
    }


def audio(data, entry, dialect, output=None):
    recordings = [record for record in entry["pronunciations"]
                  if record["dialect"] == dialect and record.get("audio_url")]
    if recordings:
        return {"word": entry["word"], "dialect": dialect, "kind": "human", "recordings": recordings}
    executable = shutil.which("espeak-ng")
    if executable is None:
        raise ValueError(f"No human recording for {entry['word']!r} in {dialect}. Install eSpeak NG for synthetic audio.")
    word = entry["word"]
    voice = "en-gb-x-rp" if dialect == "en-gb" else "en-us"
    filename = quote(word, safe="") + ".wav"
    destination = output or (data / "local" / "pronunciation-audio" / dialect / filename)
    with TemporaryDirectory() as tmp:
        wav = Path(tmp) / "audio.wav"
        try:
            subprocess.run([executable, "-v", voice, "-w", str(wav), "--stdin"],
                           input=word, text=True, capture_output=True, check=True, timeout=20)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"eSpeak NG could not synthesize {word!r} in {dialect}") from exc
        payload = wav.read_bytes() if wav.is_file() else b""
        if not payload.startswith(b"RIFF"):
            raise ValueError("eSpeak NG did not produce WAV audio")
        atomic_bytes(destination, payload)
    return {"word": word, "dialect": dialect, "kind": "synthetic", "source": "eSpeak NG",
            "path": str(destination.resolve())}
