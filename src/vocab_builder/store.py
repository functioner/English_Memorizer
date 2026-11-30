"""SQLite lookup, study history, and auditable comment synchronization."""

import hashlib
import json
import sqlite3
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import headwords, merriam_webster as mw
from .dataset import atomic_text, bucket, dump, key, load, shards, source_refs, wordlist_refs, write_shard
from .schedule import next_review

STUDY_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
    word TEXT PRIMARY KEY, payload TEXT NOT NULL, ready INTEGER NOT NULL, priority TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edge (
    origin TEXT NOT NULL, target TEXT NOT NULL, kind TEXT NOT NULL,
    PRIMARY KEY (origin, target, kind)
);
CREATE INDEX IF NOT EXISTS edge_target ON edge(target);
CREATE TABLE IF NOT EXISTS headword_alias (word TEXT PRIMARY KEY, target TEXT);
CREATE TABLE IF NOT EXISTS headword_config (slot INTEGER PRIMARY KEY CHECK (slot = 1), digest TEXT);
CREATE TABLE IF NOT EXISTS progress (
    word TEXT PRIMARY KEY, reviewed INTEGER NOT NULL, due INTEGER NOT NULL,
    stability REAL NOT NULL, difficulty REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS progress_due ON progress(due);
CREATE TABLE IF NOT EXISTS review (
    token TEXT PRIMARY KEY, word TEXT NOT NULL, rating TEXT NOT NULL,
    reviewed INTEGER NOT NULL, due INTEGER NOT NULL, is_new INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS review_day ON review(reviewed);
CREATE TABLE IF NOT EXISTS review_amendment (
    token TEXT NOT NULL, word TEXT NOT NULL, previous TEXT NOT NULL, rating TEXT NOT NULL,
    amended INTEGER NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending (
    slot INTEGER PRIMARY KEY CHECK (slot = 1), token TEXT NOT NULL, word TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS note (
    word TEXT PRIMARY KEY, text TEXT NOT NULL, base TEXT NOT NULL, version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS note_history (
    word TEXT NOT NULL, version INTEGER NOT NULL, edited INTEGER NOT NULL,
    author TEXT NOT NULL, reason TEXT NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY (word, version)
);
"""


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA secure_delete = ON")
    db.executescript(SCHEMA)
    return db


def inherited_curation(word, forms, curated):
    own = curated.get(word, {})
    meanings = {item["id"]: item for item in own.get("meanings", [])}
    unmatched = dict(own.get("unmatched", {}))
    relations = list(own.get("relations", []))
    handled = set(unmatched) | {ref for item in meanings.values() for ref in item["source_rows"]}
    pending_thesaurus = False
    for form in forms:
        previous = curated.get(form, {})
        inherited = set()
        for item in previous.get("meanings", []):
            refs = set(item["source_rows"]) - handled
            if refs:
                ident = item["id"]
                meanings[ident] = {**item, "source_rows": sorted(
                    refs | set(meanings.get(ident, {}).get("source_rows", [])))}
                inherited.add(ident)
        for ref, detail in previous.get("unmatched", {}).items():
            if ref not in handled:
                unmatched[ref] = detail
        for edge in previous.get("relations", []):
            relevant = sorted(inherited.intersection(edge["meaning_ids"]))
            if relevant:
                relation = {**edge, "meaning_ids": relevant}
                if relation not in relations:
                    relations.append(relation)
        pending_thesaurus |= bool(inherited and not previous.get("thesaurus_reviewed"))
    return {"meanings": list(meanings.values()), "unmatched": unmatched, "relations": relations,
            "thesaurus_reviewed": bool(own.get("thesaurus_reviewed") and not pending_thesaurus)}


def snapshot(data, fallback=False, catalog=None, curated=None):
    raw = shards(data / "words")
    base, _ = headwords.catalog(data, raw) if catalog is None else catalog
    if curated is None:
        curated = mw.curated(data)
    pronunciation = shards(data / "local" / "pronunciations")
    evidence = shards(data / "local" / "evidence") if fallback else {}
    if fallback and evidence.keys() != raw.keys():
        missing = sorted(raw.keys() - evidence.keys())
        if not missing:
            raise ValueError("Source evidence lists words that are not in the word shards. Run seed first.")
        shown = ", ".join(missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        raise ValueError(f"Gloss entries are missing in local/evidence for {shown}. "
                         "Run seed for the GRE lists, or add them to your own list.")
    for word, base_record in base.items():
        record = dict(base_record)
        forms = record.get("headword_forms", {})
        if word in curated or any(form in curated for form in forms):
            record.update(inherited_curation(word, forms, curated))
        accent_data = pronunciation.get(word, {})
        record["pronunciations"] = [
            variant for variants in accent_data.values() for variant in variants
        ] if accent_data else list(base_record["pronunciations"])
        for form, rule in forms.items():
            if rule["kind"] == "variant":
                record["pronunciations"].extend(
                    {**variant, "spelling": form}
                    for variants in pronunciation.get(form, {}).values() for variant in variants
                )
        covered = {ref for meaning in record["meanings"] for ref in meaning["source_rows"]}
        handled = covered | set(record.get("unmatched", {}))
        refs = source_refs(record)
        wordlist = wordlist_refs(record)
        scoped = refs - wordlist
        # A spelling-only appearance can establish a study card, but it does not
        # require more senses when another source already scopes the headword.
        pending = scoped - handled if scoped else (set() if wordlist & handled else wordlist)
        record["pending_source_rows"] = sorted(pending)
        if fallback:
            record["source_glosses"] = {
                ref: details for form in (word, *forms) for ref, details in evidence.get(form, {}).items()
                if details.get("gloss", "").strip()
                and (ref not in covered or ref in record.get("unmatched", {}))
            }
        yield word, record


def audit(data, limit):
    results = {name: {"words": 0, "sample": []} for name in (
        "pending_meanings", "unmatched_meanings", "thesaurus_pending", "missing_british_ipa",
        "missing_american_ipa", "missing_british_audio", "missing_american_audio", "ipa_without_audio",
    )}
    count = 0
    curated = mw.curated(data)
    for word, record in snapshot(data, curated=curated):
        count += 1
        prons = record["pronunciations"]
        problems = {
            "pending_meanings": record["pending_source_rows"],
            "unmatched_meanings": record.get("unmatched"),
            "thesaurus_pending": not record.get("thesaurus_reviewed"),
            "missing_british_ipa": not any(p["dialect"] == "en-gb" and p.get("ipa") for p in prons),
            "missing_american_ipa": not any(p["dialect"] == "en-us" and p.get("ipa") for p in prons),
            "missing_british_audio": not any(p["dialect"] == "en-gb" and p.get("audio_url") for p in prons),
            "missing_american_audio": not any(p["dialect"] == "en-us" and p.get("audio_url") for p in prons),
            "ipa_without_audio": [p for p in prons if p.get("ipa") and not p.get("audio_url")],
        }
        for name, detail in problems.items():
            if detail:
                results[name]["words"] += 1
                if len(results[name]["sample"]) < limit:
                    results[name]["sample"].append(word)
    return {"words": count, "merriam_webster": "local" if curated else "none", **results}


def record_note(db, word, text, version, author, reason):
    db.execute("UPDATE note SET text = ?, version = ? WHERE word = ?", (text, version, word))
    db.execute("INSERT INTO note_history VALUES (?, ?, ?, ?, ?, ?)",
               (word, version, int(time.time()), author, reason, text))


def update_aliases(db, raw, rules):
    previous = dict(db.execute("SELECT word, target FROM headword_alias"))
    db.execute("DELETE FROM headword_alias")
    for form, rule in rules.items():
        if rule["kind"] == "keep":
            continue
        target = rule.get("target")
        db.execute("INSERT INTO headword_alias VALUES (?, ?)", (form, target))
        if target is None or previous.get(form) == target:
            continue
        db.execute("""
            INSERT INTO progress SELECT ?, reviewed, due, stability, difficulty FROM progress WHERE word = ?
            ON CONFLICT(word) DO UPDATE SET reviewed = excluded.reviewed, due = excluded.due,
                stability = excluded.stability, difficulty = excluded.difficulty
            WHERE excluded.reviewed > progress.reviewed
               OR (excluded.reviewed = progress.reviewed AND excluded.due < progress.due)
        """, (target, form))
        db.execute("DELETE FROM progress WHERE word = ?", (form,))
        db.execute("UPDATE review SET word = ? WHERE word = ?", (target, form))
        db.execute("UPDATE pending SET word = ? WHERE word = ?", (target, form))
        db.execute("""
            UPDATE review SET is_new = 0 WHERE word = ? AND is_new = 1 AND token != (
                SELECT token FROM review WHERE word = ? AND is_new = 1 ORDER BY reviewed, token LIMIT 1
            )
        """, (target, target))
        note = db.execute("SELECT text FROM note WHERE word = ?", (form,)).fetchone()
        old_text = note["text"] if note is not None else raw[form]["comments"]
        new = comment(db, target)
        if old_text.strip() and f"\n\n{old_text}\n\n" not in f"\n\n{new['text']}\n\n":
            revised = "\n\n".join(filter(None, (new["text"], old_text)))
            record_note(db, target, revised, new["version"] + 1, "dataset", f"Imported comment from {form}")


def build(db, data, fallback=False):
    count = ready_count = 0
    raw = shards(data / "words")
    active, rules = headwords.catalog(data, raw)
    targets = {form: rule.get("target") for form, rule in rules.items()}
    version = db.execute("PRAGMA user_version").fetchone()[0]
    curated = mw.curated(data)
    with db:
        db.execute("BEGIN IMMEDIATE")
        legacy_words = {row[0] for row in db.execute("SELECT word FROM words WHERE typeof(payload) = 'blob'")}
        missing = {word for word in legacy_words & active.keys()
                   if word not in curated and not active[word].get("headword_forms", {}).keys() & curated.keys()}
        if missing:
            raise ValueError("The existing study database contains legacy entries. Restore the original "
                             f"Merriam-Webster shards for {', '.join(sorted(missing)[:3])}. {mw.MIGRATE}")
        db.execute("DELETE FROM words")
        db.execute("DELETE FROM edge")
        db.execute("DROP TABLE IF EXISTS licensed_edge")
        for word, record in snapshot(data, fallback, (active, rules), curated):
            ready = bool(record["meanings"] or record.get("source_glosses"))
            comments = record.pop("comments")
            payload = dump(record)
            edges = [(targets.get(term) or term, edge["kind"]) for edge in record["relations"]
                     if (term := key(edge["word"]))]
            db.executemany("INSERT OR IGNORE INTO edge VALUES (?, ?, ?)", (
                (word, term, kind) for term, kind in edges
            ))
            # Older databases require a value in the unused priority column.
            db.execute("INSERT INTO words VALUES (?, ?, ?, '')", (word, payload, ready))
            old = db.execute("SELECT * FROM note WHERE word = ?", (word,)).fetchone()
            if old is None:
                db.execute("INSERT INTO note VALUES (?, ?, ?, 0)", (word, comments, comments))
                if comments:
                    record_note(db, word, comments, 0, "dataset", "Imported initial comment")
            elif old["base"] != comments:
                if old["text"] not in (comments, old["base"]):
                    raise ValueError(
                        f"Comment conflict for {word!r}: dataset and database both changed. "
                        "Compare the two versions and reconcile them before rebuilding."
                    )
                if old["text"] != comments:
                    record_note(db, word, comments, old["version"] + 1, "dataset", "Imported comment")
                db.execute("UPDATE note SET base = ? WHERE word = ?", (comments, word))
            count += 1
            ready_count += ready
        update_aliases(db, raw, rules)
        db.execute("DELETE FROM pending WHERE word NOT IN (SELECT word FROM words WHERE ready = 1)")
        db.execute("INSERT OR REPLACE INTO headword_config VALUES (1, ?)", (vocabulary_digest(data, rules),))
    if version < STUDY_VERSION:
        db.execute("VACUUM")
        db.execute(f"PRAGMA user_version = {STUDY_VERSION}")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return {"words": count, "studyable": ready_count, "merriam_webster": "local" if curated else "none"}


def vocabulary_digest(data, rules):
    manifest = data / "sources.json"
    snapshot = [rules, load(manifest) if manifest.exists() else None]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def headwords_changed(db, data):
    recorded = db.execute("SELECT digest FROM headword_config WHERE slot = 1").fetchone()
    rules = headwords.read_rules(data)
    return (recorded["digest"] != vocabulary_digest(data, rules)) if recorded else bool(rules)


def resolve_word(db, word):
    alias = db.execute("SELECT target FROM headword_alias WHERE word = ?", (word,)).fetchone()
    if alias is None:
        return word
    if alias["target"] is None:
        raise ValueError(f"{word!r} was excluded from study. See the headword decisions for its source references.")
    return alias["target"]


def lookup(db, word):
    word = resolve_word(db, word)
    row = db.execute("""SELECT words.payload, note.text, note.version
                        FROM words JOIN note USING(word) WHERE word = ?""", (word,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown word {word!r}")
    payload = row["payload"]
    if isinstance(payload, bytes):
        raise ValueError("This study entry uses the legacy format. Rebuild the study database.")
    return {**json.loads(payload), "word": word, "comments": row["text"],
            "comment_version": row["version"]}


def links(db, word):
    word = resolve_word(db, word)
    entry = lookup(db, word)
    aliases = dict(db.execute("SELECT word, target FROM headword_alias"))
    targets = sorted({(edge["kind"], aliases.get(term) or term) for edge in entry["relations"]
                      if (term := key(edge["word"]))})
    outgoing = [
        {"word": target, "kind": kind, "in_dataset": int(db.execute(
            "SELECT 1 FROM words WHERE word = ?", (target,)
        ).fetchone() is not None)} for kind, target in targets
    ]
    incoming = {tuple(row) for row in db.execute("""
        SELECT origin AS word, kind FROM edge JOIN words ON words.word = origin
        WHERE target = ?
    """, (word,))}
    return {"word": word, "outgoing": outgoing, "incoming": [
        {"word": origin, "kind": kind} for origin, kind in sorted(incoming, key=lambda item: (item[1], item[0]))
    ]}


def comment(db, word):
    current = db.execute("SELECT text, version FROM note JOIN words USING(word) WHERE word = ?",
                         (word,)).fetchone()
    if current is None:
        raise ValueError(f"Unknown word {word!r}")
    return current


def note_history(db, word):
    word = resolve_word(db, word)
    current = comment(db, word)
    edits = db.execute("SELECT version, edited, author, reason, text FROM note_history "
                       "WHERE word = ? ORDER BY version", (word,))
    result = {"word": word, "text": current["text"], "version": current["version"],
            "history": [dict(row) for row in edits]}
    archived = db.execute("""
        SELECT note_history.* FROM headword_alias JOIN note_history USING(word)
        WHERE target = ? ORDER BY word, version
    """, (word,)).fetchall()
    if archived:
        result["headword_history"] = [dict(row) for row in archived]
    return result


def edit_note(db, word, text, version, author, reason, append=False):
    if not author.strip() or not reason.strip():
        raise ValueError("Author and reason cannot be blank")
    if append and not text.strip():
        raise ValueError("Comment to append cannot be blank")
    with db:
        db.execute("BEGIN IMMEDIATE")
        word = resolve_word(db, word)
        current = comment(db, word)
        if version is not None and current["version"] != version:
            raise ValueError("Comment changed. Read note history for the current version.")
        revised = "\n\n".join(filter(None, [current["text"], text])) if append else text
        if revised != current["text"]:
            record_note(db, word, revised, current["version"] + 1, author, reason)
        return note_history(db, word)


def export_notes(db, data):
    groups = defaultdict(dict)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT note.* FROM note JOIN words USING(word) WHERE text != base"):
            groups[bucket(row["word"])][row["word"]] = row
        changes = {}
        overrides = headwords.comment_overrides(data)
        override_changed = False
        for letter, group in groups.items():
            path = data / "words" / f"{letter}.json"
            shard = load(path) if path.exists() else {}
            for word, row in group.items():
                current = shard[word]["comments"] if word in shard else overrides.get(word, "")
                if current not in (row["text"], row["base"]):
                    raise ValueError(f"Comment conflict for {word!r}. Reconcile it before exporting.")
                if word in shard:
                    shard[word]["comments"] = row["text"]
                    changes[path] = shard
                else:
                    overrides[word] = row["text"]
                    override_changed = True
        for path, shard in changes.items():
            write_shard(path, shard)
        if override_changed:
            atomic_text(data / "headword-comments.json",
                        json.dumps(overrides, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
        db.executemany("UPDATE note SET base = text WHERE word = ?",
                       [(word,) for group in groups.values() for word in group])
    return {"exported": sum(map(len, groups.values()))}


def day_bounds(now, tz):
    start = datetime.fromtimestamp(now, ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def stats(db, tz, now=None):
    now = int(time.time()) if now is None else now
    today = day_bounds(now, tz)
    counts = dict(db.execute("SELECT rating, count(*) FROM review WHERE reviewed >= ? "
                             "GROUP BY rating", (today,)))
    sql = """
        SELECT
          (SELECT count(*) FROM words),
          (SELECT count(*) FROM words WHERE ready = 1),
          (SELECT count(*) FROM words JOIN progress USING(word)),
          (SELECT count(*) FROM words JOIN progress USING(word) WHERE ready = 1 AND due <= ?),
          (SELECT count(*) FROM words LEFT JOIN progress USING(word)
           WHERE ready = 1 AND progress.word IS NULL),
          (SELECT count(*) FROM review WHERE reviewed >= ? AND is_new = 1),
          (SELECT min(due) FROM progress JOIN words USING(word) WHERE ready = 1)
    """
    words, studyable, learned, due, new, introduced, next_due = db.execute(sql, (now, today)).fetchone()
    return {"words": words, "studyable": studyable, "started": learned, "due": due, "available_new": new,
            "introduced_today": introduced, "ratings_today": counts,
            "next_due_at": iso(next_due) if next_due is not None else None}


def prompt(db, new_limit, tz, now=None):
    now = int(time.time()) if now is None else now
    with db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("SELECT token, word FROM pending").fetchone()
        if pending:
            return dict(pending)
        entry = db.execute("SELECT word FROM progress JOIN words USING(word) "
                           "WHERE ready = 1 AND due <= ? ORDER BY due, word LIMIT 1", (now,)).fetchone()
        if entry is None and stats(db, tz, now)["introduced_today"] < new_limit:
            entry = db.execute("""
                SELECT words.word FROM words LEFT JOIN progress USING(word)
                WHERE ready = 1 AND progress.word IS NULL ORDER BY random() LIMIT 1
            """).fetchone()
        if entry is None:
            return None
        token = uuid.uuid4().hex
        db.execute("INSERT INTO pending VALUES (1, ?, ?)", (token, entry["word"]))
        return {"token": token, "word": entry["word"]}


def answer(db, token, rating, now=None):
    now = int(time.time()) if now is None else now
    with db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM review WHERE token = ?", (token,)).fetchone()
        if prior:
            if prior["rating"] != rating:
                raise ValueError("This prompt already has a different answer")
            word, due = prior["word"], prior["due"]
        else:
            pending = db.execute("SELECT word FROM pending WHERE token = ?", (token,)).fetchone()
            if pending is None:
                raise ValueError("Unknown review token. Request the next prompt first.")
            word = pending["word"]
            previous = db.execute("SELECT * FROM progress WHERE word = ?", (word,)).fetchone()
            schedule = next_review(previous, rating, now)
            due = schedule["due"]
            db.execute("INSERT OR REPLACE INTO progress VALUES (?, ?, ?, ?, ?)",
                       (word, now, due, schedule["stability"], schedule["difficulty"]))
            db.execute("INSERT INTO review VALUES (?, ?, ?, ?, ?, ?)",
                       (token, word, rating, now, due, previous is None))
            db.execute("DELETE FROM pending")
        return {"word": word, "rating": rating, "due_at": iso(due), "entry": lookup(db, word)}


def amend(db, word, rating, reason="", now=None):
    """Change the latest rating for a word and replay its reviews to reschedule it."""
    now = int(time.time()) if now is None else now
    word = resolve_word(db, word)
    with db:
        db.execute("BEGIN IMMEDIATE")
        reviews = db.execute("SELECT rowid, * FROM review WHERE word = ? ORDER BY reviewed, rowid",
                             (word,)).fetchall()
        if not reviews:
            raise ValueError(f"{word!r} has no recorded rating to amend")
        latest = reviews[-1]
        if latest["rating"] == rating:
            raise ValueError(f"The latest rating for {word!r} is already {rating}")
        db.execute("UPDATE review SET rating = ? WHERE token = ?", (rating, latest["token"]))
        db.execute("INSERT INTO review_amendment VALUES (?, ?, ?, ?, ?, ?)",
                   (latest["token"], word, latest["rating"], rating, now, reason))
        previous = None
        for row in reviews:
            answer_rating = rating if row["token"] == latest["token"] else row["rating"]
            schedule = next_review(previous, answer_rating, row["reviewed"])
            db.execute("UPDATE review SET due = ? WHERE token = ?", (schedule["due"], row["token"]))
            previous = {"reviewed": row["reviewed"], **schedule}
        db.execute("INSERT OR REPLACE INTO progress VALUES (?, ?, ?, ?, ?)",
                   (word, previous["reviewed"], previous["due"], previous["stability"], previous["difficulty"]))
    return {"word": word, "previous_rating": latest["rating"], "rating": rating,
            "due_at": iso(previous["due"]), "entry": lookup(db, word)}
