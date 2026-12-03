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

from . import merriam_webster as mw
from .dataset import (bucket, dump, https_context, key, load, merge_shards, network_error, plain,
                      shard_paths, shards, source_refs, wordlist_refs, write_shard)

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
        PRAGMA temp_store = FILE;
        CREATE TEMP TABLE mw_archive (
            provider TEXT, word TEXT, query TEXT, body TEXT,
            PRIMARY KEY (provider, word)
        );
        CREATE TEMP VIEW cached_response AS
            SELECT provider, word, query, body FROM response
            UNION ALL
            SELECT archive.provider, archive.word, archive.query, archive.body
            FROM mw_archive AS archive
            WHERE NOT EXISTS (SELECT 1 FROM response AS local
                              WHERE local.provider = archive.provider AND local.word = archive.word);
    """)
    return db


def load_mw_archive(db, data, only=None, words=None):
    root = mw.directory(data) / "responses"
    letters = {bucket(word) for word in words} if words is not None else None
    with db:
        for provider in ((only,) if only else MW_PROVIDERS):
            for path in shard_paths(root / provider, ".json"):
                if letters is not None and path.stem not in letters:
                    continue
                records = merge_shards([(path, load(path))])
                for record in records.values():
                    if not isinstance(record.get("query"), str) or not isinstance(record.get("body"), list):
                        raise ValueError(f"Invalid Merriam-Webster response record in {path}")
                db.executemany("INSERT INTO mw_archive VALUES (?, ?, ?, ?)", (
                    (provider, word, record["query"], dump(record["body"])) for word, record in records.items()
                ))


def backup_mw(db, data):
    """Move saved MW lookups into the asset checkout before clearing their staging rows."""
    root = mw.directory(data) / "responses"
    groups = {}
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT * FROM response WHERE provider IN ('collegiate', 'thesaurus')"):
            provider, word, lookup, body = row
            path = root / provider / f"{bucket(word)}.json"
            groups.setdefault(path, {})[word] = {"query": lookup, "body": decode_body(body)}
        for path, staged in groups.items():
            records = merge_shards([(path, load(path))]) if path.exists() else {}
            records.update(staged)
            write_shard(path, records)
        deleted = db.execute("DELETE FROM response WHERE provider IN ('collegiate', 'thesaurus')").rowcount
    return {"responses_written": deleted, "shards_written": len(groups)}


def request_settings(provider, data=None):
    if provider in MW_PROVIDERS:
        key_value = mw.api_keys((provider,), data=data)[provider]
        base = f"https://www.dictionaryapi.com/api/v3/references/{provider}/json/"
        return base, {"key": key_value}, {}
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


def save_response(db, provider, word, lookup, body):
    with db:
        db.execute("INSERT OR REPLACE INTO response VALUES (?, ?, ?, ?)", (provider, word, lookup, dump(body)))


def fetch(db, provider, words, limit, daily_limit, query=None, refresh=False, delay=0.0, *, data=None):
    if query is not None and len(words) != 1:
        raise ValueError("--query requires exactly one lookup")
    if provider in MW_PROVIDERS and db.execute(
        "SELECT 1 FROM response WHERE provider = ? AND typeof(body) = 'blob' LIMIT 1", (provider,)
    ).fetchone():
        raise ValueError(f"Legacy cached responses are present. {mw.MIGRATE}")
    settings = None
    report = {"provider": provider, "attempted": 0, "saved": 0, "missing": 0}
    for word in words:
        if not refresh and db.execute(
            "SELECT 1 FROM cached_response WHERE provider = ? AND word = ?", (provider, word)
        ).fetchone():
            continue
        if report["attempted"] >= limit:
            break
        if settings is None:
            settings = request_settings(provider, data)
        base, params, auth = settings
        if delay and report["attempted"]:
            time.sleep(delay)
        if not reserve(db, provider, daily_limit):
            report["quota_reached"] = True
            break
        report["attempted"] += 1
        lookup = query or word
        if provider in MW_PROVIDERS:
            lookup = plain(lookup)  # the API misses accented spellings such as blasé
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
        save_response(db, provider, word, lookup, body)
        report["saved"] += 1
        if not (body["results"] if isinstance(body, dict)
                else any(isinstance(item, dict) for item in body)):
            report["missing"] += 1
    return report


def decode_body(stored):
    if isinstance(stored, bytes):
        raise ValueError(f"This cached response uses the legacy format. {mw.MIGRATE}")
    return json.loads(stored)


def response_for(db, provider, word):
    row = db.execute("SELECT query, body FROM cached_response WHERE provider = ? AND word = ?",
                     (provider, word)).fetchone()
    return (row["query"], decode_body(row["body"])) if row else (word, None)


def cached_misses(db, rules, word, include_reviewed):
    selected = key(word) if word is not None else None
    result = []
    for row in db.execute("SELECT * FROM cached_response WHERE provider = 'collegiate' ORDER BY word"):
        term = row["word"]
        if selected is not None and term != selected and rules.get(term, {}).get("target") != selected:
            continue
        if selected is None and not include_reviewed and term in rules:
            continue
        body = decode_body(row["body"])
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
    lookup_key = plain(key(lookup))
    for entry in body or []:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("meta", {})
        ident = meta.get("id")
        if not ident:
            continue
        headword = entry.get("hwi", {}).get("hw", "").replace("*", "")
        runs = [run for run in entry.get("dros", [])
                if plain(key(run.get("drp", ""))) == lookup_key
                or lookup_key in {plain(key(v["va"])) for v in run.get("vrs", []) if "va" in v}]
        own = {plain(key(value)) for value in (ident.split(":")[0], headword)}
        undefined = {plain(key(run["ure"].replace("*", ""))) for run in entry.get("uros", []) if "ure" in run}
        stems = {plain(key(value)) for value in meta.get("stems", [])} - undefined
        if not runs and lookup_key in own | stems:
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


def candidates(db, data, word, record, evidence=None, curated=None):
    if evidence is None:
        evidence = shards(data / "local" / "evidence")
    if curated is None:
        curated = mw.curated(data)
    forms = record.get("headword_forms", {})
    result = {"word": word, "source_rows": sorted(source_refs(record)),
              "headword_only_source_rows": sorted(wordlist_refs(record)),
              "headword_forms": forms, "evidence": {
                  ref: details for form in (word, *forms)
                  for ref, details in evidence.get(form, {}).items()
              }}
    for provider in MW_PROVIDERS:
        lookup, body = response_for(db, provider, word)
        result[provider] = {
            "lookup": lookup, "fetched": body is not None,
            "senses": mw_candidates(body, lookup),
            "suggestions": [item for item in body or [] if isinstance(item, str)],
        }
        for form, rule in forms.items():
            form_lookup, form_body = response_for(db, provider, form)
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
    if previous := curated.get(word):
        result["previous_decision"] = previous.get("decision")
    for form in forms:
        old = curated.get(form)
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
            record = groups[letter].setdefault(word, {})
            for dialect, variants in by_dialect.items():
                record[dialect] = [item for item in record.get(dialect, [])
                                   if item.get("source") != "Oxford Languages"] + variants
    for letter, group in groups.items():
        write_shard(directory / f"{letter}.json", group)
    return sum(map(len, groups.values()))


def curate(db, data, words, decisions):
    groups = {}
    evidence = shards(data / "local" / "evidence")
    curated = mw.curated(data)
    for word, decision in decisions.items():
        if word not in words:
            raise ValueError(f"Unknown headword {word!r}")
        if not isinstance(decision, dict) or set(decision) - {"rows", "thesaurus", "unmatched"}:
            raise ValueError(f"{word}: expected rows, thesaurus and optional unmatched mappings")
        available = candidates(db, data, word, words[word], evidence, curated)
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
            groups[letter] = {term: record for term, record in curated.items() if bucket(term) == letter}
        groups[letter][word] = {
            "meanings": meanings, "relations": relations, "unmatched": gaps,
            "thesaurus_reviewed": "thesaurus" in decision and available["thesaurus"]["fetched"],
            "decision": decision,
        }
    for letter, group in groups.items():
        mw.write_curated(mw.directory(data) / f"{letter}.json", group)
    return len(decisions)
