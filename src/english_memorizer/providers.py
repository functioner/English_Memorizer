"""Resumable acquisition and parsing for licensed dictionary data."""

import hashlib
import json
import os
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import secure
from .dataset import bucket, dump, https_context, key, load, network_error, shards, source_refs, wordlist_refs, write_shard

PROVIDERS = ("collegiate", "thesaurus", "en-gb", "en-us")
MW_PROVIDERS = ("collegiate", "thesaurus")
RELATIONS = {
    "syn_list": "synonym", "ant_list": "antonym", "rel_list": "related",
    "near_list": "near_antonym", "phrase_list": "idiomatic_phrase",
    "sim_list": "synonym_or_near_synonym", "opp_list": "antonym_or_near_antonym",
}


def connect_cache(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA secure_delete = ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS response (
            provider TEXT, word TEXT, query TEXT, body TEXT,
            PRIMARY KEY (provider, word)
        );
        CREATE TABLE IF NOT EXISTS request_log (provider TEXT, attempted INTEGER);
        CREATE INDEX IF NOT EXISTS provider_attempt ON request_log(provider, attempted);
    """)
    return db


def request_settings(provider, keys=None):
    if provider in MW_PROVIDERS:
        if keys is None:
            raise ValueError("Merriam-Webster keys are required")
        base = f"https://www.dictionaryapi.com/api/v3/references/{provider}/json/"
        return base, {"key": keys.key_for(provider)}, {}
    if not all(os.environ.get(name) for name in ("OXFORD_APP_ID", "OXFORD_APP_KEY")):
        raise ValueError("Set OXFORD_APP_ID and OXFORD_APP_KEY")
    return f"https://od-api.oxforddictionaries.com/api/v2/words/{provider}", {}, {
        "app_id": os.environ["OXFORD_APP_ID"], "app_key": os.environ["OXFORD_APP_KEY"],
    }


def reserve(db, provider, daily_limit):
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM request_log WHERE attempted <= ?", (now - 86400,))
        count = db.execute(
            "SELECT count(*) FROM request_log WHERE provider = ?", (provider,)
        ).fetchone()[0]
        if count >= daily_limit:
            return False
        db.execute("INSERT INTO request_log VALUES (?, ?)", (provider, now))
    return True


def response_context(provider, word):
    return f"response/{provider}/{word}".encode()


def save_response(db, provider, word, lookup, body, keys=None):
    """Cache a response; Merriam-Webster bodies are encrypted with the MW keys."""
    text = dump(body)
    if provider in MW_PROVIDERS:
        if keys is None:
            raise ValueError("Merriam-Webster keys are required")
        stored = secure.encrypt(keys, text.encode("utf-8"), response_context(provider, word))
    else:
        stored = text
    with db:
        db.execute("INSERT OR REPLACE INTO response VALUES (?, ?, ?, ?)", (provider, word, lookup, stored))


def fetch(db, provider, words, limit, daily_limit, query=None, refresh=False, keys=None):
    if query is not None and len(words) != 1:
        raise ValueError("--query requires exactly one lookup")
    base, params, auth = request_settings(provider, keys)
    report = {"provider": provider, "attempted": 0, "saved": 0, "missing": 0}
    for word in words:
        if not refresh and db.execute(
            "SELECT 1 FROM response WHERE provider = ? AND word = ?", (provider, word)
        ).fetchone():
            continue
        if report["attempted"] >= limit:
            break
        if not reserve(db, provider, daily_limit):
            report["quota_reached"] = True
            break
        report["attempted"] += 1
        lookup = query or word
        if provider.startswith("en-"):
            url = base + "?" + urlencode({"q": lookup, "fields": "pronunciations"})
        else:
            url = base + quote(lookup, safe="") + "?" + urlencode(params)
        try:
            with urlopen(Request(url, headers={"Accept": "application/json", **auth}), timeout=30,
                         context=https_context()) as r:
                body = json.load(r)
            if provider.startswith("en-"):
                if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                    raise ValueError("unexpected Oxford response shape")
            elif not isinstance(body, list):
                raise ValueError("unexpected Merriam-Webster response shape")
        except HTTPError as exc:
            if exc.code == 404 and provider.startswith("en-"):
                body = {"results": []}
            else:
                raise ValueError(f"{provider} HTTP {exc.code} for {word!r}. Saved work can be resumed.") from None
        except (URLError, TimeoutError, ValueError) as exc:
            raise ValueError(f"{provider} request failed for {word!r} ({network_error(exc)}). "
                             "Saved work can be resumed.") from None
        save_response(db, provider, word, lookup, body, keys)
        report["saved"] += 1
        if not (body["results"] if isinstance(body, dict)
                else any(isinstance(item, dict) for item in body)):
            report["missing"] += 1
    return report


def decode_body(provider, word, stored, keys=None):
    if secure.is_encrypted(stored):
        if keys is None:
            raise ValueError("Merriam-Webster keys are required to read cached responses")
        stored = secure.decrypt(keys, stored, response_context(provider, word))
    elif provider in MW_PROVIDERS:
        raise ValueError("Plaintext Merriam-Webster responses found. Run `./memo mw-encrypt`.")
    return json.loads(stored)


def response_for(db, provider, word, keys=None):
    row = db.execute("SELECT query, body FROM response WHERE provider = ? AND word = ?",
                     (provider, word)).fetchone()
    return (row["query"], decode_body(provider, word, row["body"], keys)) if row else (word, None)


def cached_misses(db, rules, word, include_reviewed, keys):
    selected = key(word) if word is not None else None
    result = []
    for row in db.execute("SELECT * FROM response WHERE provider = 'collegiate' ORDER BY word"):
        term = row["word"]
        if selected is not None and term != selected and rules.get(term, {}).get("target") != selected:
            continue
        if selected is None and not include_reviewed and term in rules:
            continue
        body = decode_body("collegiate", term, row["body"], keys)
        if not mw_candidates(body, row["query"]):
            result.append({"word": term, "lookup": row["query"],
                           "suggestions": [item for item in body if isinstance(item, str)]})
    return result


def nodes(obj):
    if isinstance(obj, dict):
        yield obj
        for item in obj.values():
            yield from nodes(item)
    elif isinstance(obj, list):
        for item in obj:
            yield from nodes(item)


LINK = re.compile(r"\{(?:a_link|d_link|i_link|et_link|mat|sx|dxt|dx|ds|dsa|ma)\|([^|}]+)[^}]*\}")
MARKUP = re.compile(r"\{/?[a-z][a-z0-9_]*\}")


def display(text):
    text = LINK.sub(r"\1", text)
    return " ".join(MARKUP.sub("", text.replace("{bc}", " ")).split())


def ids(entry, kind, num, definition):
    # Use content and provider identifiers so a new API ordering cannot silently
    # redirect an old curation choice to a different definition.
    digest = hashlib.sha256(dump([kind, num, definition]).encode()).hexdigest()[:16]
    return f"{entry}:{digest}"


def mw_candidates(body, lookup):
    result = {}
    lookup_key = key(lookup)
    for entry in body or []:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("meta", {})
        ident = meta.get("id")
        if not ident:
            continue
        headword = entry.get("hwi", {}).get("hw", "").replace("*", "")
        runs = [run for run in entry.get("dros", [])
                if key(run.get("drp", "")) == lookup_key
                or lookup_key in {key(v["va"]) for v in run.get("vrs", []) if "va" in v}]
        accepted = [ident.split(":")[0], headword, *meta.get("stems", [])]
        undefined = {key(run["ure"].replace("*", "")) for run in entry.get("uros", []) if "ure" in run}
        if not runs and lookup_key in {key(value) for value in accepted} - undefined:
            runs = [entry]
        for block in runs:
            entry_id = ident if block is entry else f"{ident}/{block['drp']}"
            part = block.get("fl") or block.get("gram") or ("phrasal verb" if block is not entry else "")
            for node in nodes(block.get("def", [])):
                if "dt" not in node:
                    continue
                parsed = parse_sense(node, block, entry_id, part)
                if parsed:
                    result[parsed["id"]] = parsed
    return result


def parse_sense(node, block, entry_id, part):
    definition = []
    examples = []
    usage = []
    for kind, content in node["dt"]:
        if kind == "text":
            definition.append(display(content))
        elif kind == "vis":
            examples.extend(display(item["t"]) for item in content if "t" in item)
        elif kind in ("uns", "snote", "ca", "bnw", "ri", "dxn", "uro"):
            usage.extend(display(item) for item in nested_text(content))
    if not any(definition):
        return None
    labels = [*block.get("lbs", []), *node.get("lbs", []), *node.get("sls", [])]
    usage.extend(node[field] for field in ("sgram", "sd") if node.get(field))
    sense = ids(entry_id, part, node.get("sn"), definition)
    relations = []
    for field, relation in RELATIONS.items():
        for group, terms in enumerate(node.get(field, []), 1):
            for term in terms:
                spellings = [term.get("wd", "")]
                for variant in (*term.get("wvrs", []), *term.get("wvbvrs", [])):
                    spelling = variant.get("wva") or variant.get("wvbva")
                    if spelling:
                        spellings.append(spelling)
                for spelling in spellings:
                    if spelling := display(spelling):
                        relations.append({"kind": relation, "word": spelling,
                                          "group": group, "labels": term.get("wsls", [])})
    return {
        "id": sense, "entry": entry_id, "part_of_speech": part,
        "sense_number": node.get("sn", ""), "definition": " ".join(definition),
        "examples": examples, "usage": usage, "labels": labels, "relations": relations,
    }


def nested_text(obj):
    if isinstance(obj, dict):
        for name, value in obj.items():
            if name in ("t", "tx") and isinstance(value, str):
                yield value
            elif isinstance(value, (list, dict)):
                yield from nested_text(value)
    elif isinstance(obj, list):
        if len(obj) == 2 and obj[0] in ("text", "t") and isinstance(obj[1], str):
            yield obj[1]
        else:
            for item in obj:
                yield from nested_text(item)


def oxford_pronunciations(body, dialect):
    records = []
    for node in nodes(body or {}):
        for pron in node.get("pronunciations", []):
            if pron.get("phoneticNotation", "").upper() != "IPA" or not pron.get("phoneticSpelling"):
                continue
            item = {
                "dialect": dialect, "ipa": pron["phoneticSpelling"],
                "audio_url": pron.get("audioFile") or None,
                "labels": pron.get("dialects", []), "source": "Oxford Languages",
            }
            if item not in records:
                records.append(item)
    return records


def candidates(db, data, word, record, keys, evidence=None):
    if evidence is None:
        evidence = shards(data / "local" / "evidence")
    forms = record.get("headword_forms", {})
    result = {"word": word, "source_rows": sorted(source_refs(record)),
              "headword_only_source_rows": sorted(wordlist_refs(record)),
              "headword_forms": forms, "evidence": {
                  ref: details for form in (word, *forms)
                  for ref, details in evidence.get(form, {}).items()
              }}
    for provider in MW_PROVIDERS:
        lookup, body = response_for(db, provider, word, keys)
        result[provider] = {
            "lookup": lookup, "fetched": body is not None,
            "senses": mw_candidates(body, lookup),
            "suggestions": [item for item in body or [] if isinstance(item, str)],
        }
        for form, rule in forms.items():
            form_lookup, form_body = response_for(db, provider, form, keys)
            if form_body is None:
                continue
            previous_lookup = result[provider].setdefault("form_lookups", {})
            previous_lookup[form] = {
                "lookup": form_lookup,
                "suggestions": [item for item in form_body if isinstance(item, str)],
            }
            if rule["kind"] == "variant" or key(form_lookup) == word:
                for ident, sense in mw_candidates(form_body, form_lookup).items():
                    result[provider]["senses"].setdefault(ident, {**sense, "lookup_form": form})
    if secure.legacy_shards(data):
        raise ValueError("Plaintext Merriam-Webster data found in local/curated. Run `./memo mw-encrypt`.")
    previous = secure.read_mw_shard(data, bucket(word), keys).get(word)
    if previous:
        result["previous_decision"] = previous.get("decision")
    for form in forms:
        old = secure.read_mw_shard(data, bucket(form), keys).get(form)
        if old and old.get("decision"):
            result.setdefault("previous_form_decisions", {})[form] = old["decision"]
    return result


def save_pronunciations(db, data, words):
    directory = data / "local" / "pronunciations"
    groups = {}
    for word in words:
        by_dialect = {}
        for dialect in ("en-gb", "en-us"):
            _, body = response_for(db, dialect, word)
            if body is not None:
                by_dialect[dialect] = oxford_pronunciations(body, dialect)
        if by_dialect:
            letter = bucket(word)
            if letter not in groups:
                path = directory / f"{letter}.json"
                groups[letter] = load(path) if path.exists() else {}
            groups[letter][word] = by_dialect
    for letter, group in groups.items():
        write_shard(directory / f"{letter}.json", group)
    return sum(map(len, groups.values()))


def curate(db, data, words, decisions, keys):
    groups = {}
    evidence = shards(data / "local" / "evidence")
    for word, decision in decisions.items():
        if word not in words:
            raise ValueError(f"Unknown headword {word!r}")
        if not isinstance(decision, dict) or set(decision) - {"rows", "thesaurus", "unmatched"}:
            raise ValueError(f"{word}: expected rows, thesaurus and optional unmatched mappings")
        available = candidates(db, data, word, words[word], keys, evidence)
        dictionary = available["collegiate"]["senses"]
        thesaurus = available["thesaurus"]["senses"]
        rows = decision.get("rows", {})
        gaps = decision.get("unmatched", {})
        thes = decision.get("thesaurus", {})
        refs = source_refs(words[word])
        if not all(isinstance(part, dict) for part in (rows, gaps, thes)):
            raise ValueError(f"{word}: decisions must be JSON objects")
        if (set(rows) | set(gaps)) - refs:
            raise ValueError(f"{word}: unknown source row references")
        wordlist = wordlist_refs(words[word])
        if refs - wordlist and (set(rows) | set(gaps)) & wordlist:
            raise ValueError(f"{word}: use source rows with glosses to scope the meanings")
        if any(not isinstance(note, str) or not note.strip() for note in gaps.values()):
            raise ValueError(f"{word}: unmatched rows need an explanation")
        meaning_rows = {}
        for ref, selected in rows.items():
            if not isinstance(selected, list) or not selected or set(selected) - dictionary.keys():
                raise ValueError(f"{word}: invalid dictionary senses for {ref}")
            for sense in dict.fromkeys(selected):
                meaning_rows.setdefault(sense, []).append(ref)
        meanings = [{**{k: v for k, v in dictionary[sense].items() if k != "relations"},
                     "source": "Merriam-Webster Collegiate Dictionary", "source_rows": cited}
                    for sense, cited in meaning_rows.items()]
        relations = []
        for sense, matches in thes.items():
            if (sense not in thesaurus or not isinstance(matches, list) or not matches
                    or set(matches) - meaning_rows.keys()):
                raise ValueError(f"{word}: invalid thesaurus alignment for {sense}")
            relations.extend(
                {**edge, "thesaurus_sense": sense, "meaning_ids": list(dict.fromkeys(matches))}
                for edge in thesaurus[sense]["relations"]
            )
        letter = bucket(word)
        if letter not in groups:
            groups[letter] = secure.read_mw_shard(data, letter, keys)
        groups[letter][word] = {
            "meanings": meanings, "relations": relations, "unmatched": gaps,
            "thesaurus_reviewed": "thesaurus" in decision and available["thesaurus"]["fetched"],
            "decision": decision,
        }
    for letter, group in groups.items():
        secure.write_mw_shard(data, letter, group, keys)
    return len(decisions)


def mw_encrypt(db, data, keys, old_keys=None):
    """Encrypt legacy plaintext MW data and re-encrypt data made with old keys."""
    current = secure.key_id(keys)
    report = {"responses": 0, "shards": 0, "legacy_shards": 0}

    def readable(blob, context):
        if secure.blob_key_id(blob) == current:
            secure.decrypt(keys, blob, context)
            return None
        if old_keys is None or secure.blob_key_id(blob) != secure.key_id(old_keys):
            raise ValueError("Data encrypted with other keys. Pass --from-keys with the keys that made it.")
        return secure.decrypt(old_keys, blob, context)

    # Validate and prepare shards before changing the response cache. A retry
    # can finish after an interruption between atomically written files.
    updates = {}
    for path in secure.shard_paths(secure.mw_dir(data), secure.SUFFIX):
        plain = readable(path.read_bytes(), secure.shard_context(path.stem))
        if plain is not None:
            updates[path.stem] = json.loads(plain)
            report["shards"] += 1
    legacy_paths = secure.legacy_shards(data)
    for path in legacy_paths:
        legacy = load(path)
        merged = updates.get(path.stem)
        if merged is None:
            merged = secure.read_mw_shard(data, path.stem, keys)
        clash = sorted(word for word in merged.keys() & legacy.keys() if merged[word] != legacy[word])
        if clash:
            raise ValueError(f"{path}: conflicting words in encrypted data: {', '.join(clash[:5])}")
        updates[path.stem] = {**merged, **legacy}
        report["legacy_shards"] += 1

    had_plaintext = False
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT provider, word, body FROM response WHERE provider IN (?, ?)",
                          MW_PROVIDERS).fetchall()
        for row in rows:
            context = response_context(row["provider"], row["word"])
            if secure.is_encrypted(row["body"]):
                plain = readable(row["body"], context)
                if plain is None:
                    continue
            else:
                had_plaintext = True
                body = row["body"]
                plain = body.encode("utf-8") if isinstance(body, str) else bytes(body)
                json.loads(plain)
            db.execute("UPDATE response SET body = ? WHERE provider = ? AND word = ?",
                       (secure.encrypt(keys, plain, context), row["provider"], row["word"]))
            report["responses"] += 1

    if had_plaintext:
        db.execute("VACUUM")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for letter, records in updates.items():
        secure.write_mw_shard(data, letter, records, keys)
    for path in legacy_paths:
        path.unlink()
    return report
