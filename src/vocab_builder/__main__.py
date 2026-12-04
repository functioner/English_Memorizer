"""Command line for a single-user vocabulary store over SSH or locally."""

import argparse
import json
import math
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from . import headwords, merriam_webster, pronunciation, providers, store, typos
from .dataset import DATA, ROOT, key, load, seed, setting, shards, write_lock
from .schedule import RATINGS

DEFAULT_DB = ROOT / "state" / "vocab.sqlite3"


def at_least(minimum):
    def convert(value):
        number = int(value)
        if number < minimum:
            raise argparse.ArgumentTypeError(f"expected an integer >= {minimum}")
        return number
    return convert


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("expected a finite number of seconds >= 0")
    return number


def parser():
    cli = argparse.ArgumentParser(prog="vocab", description=__doc__)
    cli.add_argument("--data", type=Path, default=Path(setting("DATA", DATA)))
    cli.add_argument("--db", type=Path, default=Path(setting("DB", DEFAULT_DB)))
    cli.add_argument("--tz", default=setting("TZ", "UTC"),
                     help="IANA timezone for daily counts (default UTC)")
    commands = cli.add_subparsers(required=True, dest="command")

    cmd = commands.add_parser("seed", help="rebuild source evidence from the pinned GRE inputs")
    cmd.add_argument("--from-dir", type=Path, help="use a local directory with the original CSVs and Barron's APKG")

    cmd = commands.add_parser("headwords", help="audit and resolve spelling issues")
    actions = cmd.add_subparsers(required=True, dest="headword_action")
    action = actions.add_parser("scan", help="inspect spelling patterns, source glosses, and optional cached misses")
    action.add_argument("word", nargs="?")
    action.add_argument("--include-reviewed", action="store_true")
    action.add_argument("--cached", action="store_true", help="include existing dictionary misses without requesting data")
    action = actions.add_parser("set", help="record or reset a headword decision")
    action.add_argument("word")
    action.add_argument("kind", choices=(*headwords.KINDS, "reset"))
    action.add_argument("--to", metavar="HEADWORD")
    action.add_argument("--reason")
    action = actions.add_parser("suspects", help="list possible typos from cached dictionary misses")
    action.add_argument("word", nargs="?")
    action.add_argument("--limit", type=at_least(1))
    action = actions.add_parser("verify", help="check a proposed spelling against Merriam-Webster")
    action.add_argument("word")
    action.add_argument("--to", metavar="HEADWORD", required=True)
    action.add_argument("--fetch", action="store_true", help="spend one Collegiate request if it isn't cached")
    action.add_argument("--apply", choices=typos.KINDS, help="record the decision once Merriam-Webster has senses")
    action.add_argument("--reason")

    cmd = commands.add_parser("fetch", help="fetch one licensed provider in a resumable batch")
    cmd.add_argument("provider", choices=providers.PROVIDERS)
    cmd.add_argument("--limit", type=at_least(1), default=100)
    cmd.add_argument("--daily-limit", type=at_least(1), help="rolling 24-hour cap for this provider")
    scope = cmd.add_mutually_exclusive_group()
    scope.add_argument("--word", action="append", help="target one or more specific headwords")
    scope.add_argument("--form", help="fetch an explicitly reviewed variant with its own spelling")
    cmd.add_argument("--query", help="alternate provider spelling for a single --word or --form")
    cmd.add_argument("--refresh", action="store_true", help="request already cached entries again")
    cmd.add_argument("--delay", type=seconds, default=1.0, metavar="SECONDS",
                     help="pause between requests (default 1.0)")

    cmd = commands.add_parser("candidates", help="inspect GRE evidence and dictionary sense IDs")
    cmd.add_argument("words", nargs="*", metavar="WORD")
    cmd.add_argument("--pending", type=at_least(1), metavar="LIMIT",
                     help="inspect the next batch with dictionary data and unfinished curation")

    cmd = commands.add_parser("curate", help="apply word-keyed JSON sense decisions")
    cmd.add_argument("file", type=Path)
    cmd = commands.add_parser("pronunciations", help="import Wiktionary pronunciations with ipa-dict fallback")
    source = cmd.add_mutually_exclusive_group()
    source.add_argument("--wiktionary-file", type=Path, help="read a Wiktextract JSONL or JSONL gzip dump")
    source.add_argument("--full-wiktionary", action="store_true", help="stream the full Kaikki dump")
    source.add_argument("--ipa-dict-only", action="store_true", help="fetch only the two IPA wordlists")
    source.add_argument("--from-oxford-cache", action="store_true", help="reuse existing licensed Oxford responses")
    cmd.add_argument("--ipa-dict-dir", type=Path, help="read en_UK.txt and en_US.txt from this directory")

    cmd = commands.add_parser("audio", help="get a human recording link or generate synthetic audio")
    cmd.add_argument("word")
    cmd.add_argument("--dialect", choices=pronunciation.IPA_FILES, default="en-gb")
    cmd.add_argument("--output", type=Path, help="write synthesized WAV audio here")

    cmd = commands.add_parser("mw-migrate", help="convert legacy Merriam-Webster data to readable JSON")
    cmd.add_argument("--from-keys", type=Path, metavar="FILE", help="key file used for legacy encrypted data")
    commands.add_parser("mw-backup", help="move previously saved Merriam-Webster responses into the private checkout")

    cmd = commands.add_parser("audit", help="count unfinished or unavailable enrichment")
    cmd.add_argument("--sample", type=at_least(0), default=10)

    cmd = commands.add_parser("build", help="load dataset into SQLite and retain study progress")
    cmd.add_argument("--source-fallback", action="store_true", help="include original GRE glosses for uncovered rows")

    for name, help_text in (("show", "look up a word"), ("links", "show thesaurus graph edges"),
                            ("notes", "read a comment and its revision history")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("word")

    for name, help_text in (("next", "get or resume a prompt without its answer"),
                            ("study", "study in an interactive terminal")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("--new-limit", type=at_least(0), default=10,
                         help="maximum new words per local day (default 10)")
        if name == "study":
            cmd.add_argument("--limit", type=at_least(1), default=20,
                             help="maximum prompts in this session (default 20)")

    cmd = commands.add_parser("answer", help="record recall and reveal the word entry")
    cmd.add_argument("token")
    cmd.add_argument("rating", choices=RATINGS)
    cmd = commands.add_parser("amend", help="correct the latest rating for a word and reschedule it")
    cmd.add_argument("word")
    cmd.add_argument("rating", choices=RATINGS)
    cmd.add_argument("--reason", default="", help="why the rating changed")
    commands.add_parser("stats", help="show today's study activity and next due time")

    for name, help_text in (("note-add", "append a comment"), ("note-set", "replace or consolidate a comment")):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("word")
        cmd.add_argument("--author", default="learner")
        cmd.add_argument("--reason", required=True)
        if name == "note-set":
            cmd.add_argument("--if-version", type=at_least(0), required=True)
        content = cmd.add_mutually_exclusive_group(required=True)
        content.add_argument("--text")
        content.add_argument("--stdin", action="store_true")
    commands.add_parser("export-notes", help="write SQLite comments back to versionable JSON shards")
    return cli


def checked_words(data, requested):
    words, rules = headwords.catalog(data)

    def lookup(word):
        term = key(word)
        if term not in rules or rules[term]["kind"] == "keep":
            return term
        target = rules[term].get("target")
        if target is None:
            raise ValueError(f"{term!r} was excluded from study. Inspect it with headwords scan.")
        return target
    selected = list(dict.fromkeys(lookup(word) for word in requested)) if requested else sorted(words)
    if unknown := set(selected) - words.keys():
        raise ValueError(f"Unknown word(s): {', '.join(sorted(unknown))}")
    return words, selected


def enrichment(args):
    requested = args.word if args.command == "fetch" else getattr(args, "words", None)
    cache = args.data / "local" / "responses.sqlite3"
    with write_lock(args.data), closing(providers.connect_cache(cache)) as db:
        words, selected = checked_words(args.data, requested)
        variants = {form for record in words.values()
                    for form, rule in record.get("headword_forms", {}).items() if rule["kind"] == "variant"}
        if args.command == "fetch":
            if args.form is not None:
                form = key(args.form)
                if form not in variants:
                    raise ValueError("--form requires a reviewed variant. Use --word for a canonical headword.")
                selected = [form]
            if args.query is not None and args.form is None and len(args.word or []) != 1:
                raise ValueError("--query requires exactly one --word or --form")
            is_mw = args.provider in providers.MW_PROVIDERS
            daily = args.daily_limit if args.daily_limit is not None else (1000 if is_mw else 100)
            if is_mw:
                merriam_webster.require_checkout(args.data)
                providers.backup_mw(db, args.data)
                providers.load_mw_archive(db, args.data, args.provider,
                                          selected if args.word or args.form else None)
                try:
                    report = providers.fetch(db, args.provider, selected, args.limit, daily,
                                             args.query, args.refresh or args.query is not None, args.delay,
                                             data=args.data)
                    if args.provider == "collegiate":
                        report["typo_suspects"] = typos.suspects(db, args.data)["count"]
                        if report["typo_suspects"]:
                            report["next_step"] = ("Audit typos before curating: ./vocab headwords suspects "
                                                   "(docs/dataset.md#typo-audit-with-the-agent)")
                    return report
                finally:
                    providers.backup_mw(db, args.data)
            return providers.fetch(db, args.provider, selected, args.limit, daily,
                                   args.query, args.refresh or args.query is not None, args.delay)
        if args.command == "candidates":
            if args.pending and args.words:
                raise ValueError("Choose either explicit words or --pending")
            if not args.pending and not args.words:
                raise ValueError("Provide at least one word or --pending")
            lookups = None
            if args.words:
                lookups = {form for word in selected for form in (word, *words[word].get("headword_forms", {}))}
            providers.load_mw_archive(db, args.data, words=lookups)
            if args.pending:
                fetched = {provider: {row[0] for row in db.execute(
                    "SELECT word FROM cached_response WHERE provider = ?", (provider,)
                )} for provider in providers.MW_PROVIDERS}
                selected = [
                    word for word, record in store.snapshot(args.data)
                    if word in fetched["collegiate"] and (
                        record["pending_source_rows"] or
                        (word in fetched["thesaurus"] and not record.get("thesaurus_reviewed"))
                    )
                ][:args.pending]
            evidence = shards(args.data / "local" / "evidence")
            curated = merriam_webster.curated(args.data)
            return [providers.candidates(db, args.data, word, words[word], evidence, curated) for word in selected]
        if args.command == "curate":
            merriam_webster.require_checkout(args.data)
            decisions = load(args.file)
            if not isinstance(decisions, dict):
                raise ValueError("Curation decisions must be a JSON object keyed by word")
            lookups = {form for word in decisions for form in (word, *words.get(word, {}).get("headword_forms", {}))}
            providers.load_mw_archive(db, args.data, words=lookups)
            return {"words_written": providers.curate(db, args.data, words, decisions)}
        return {"words_written": providers.save_pronunciations(db, args.data, [*selected, *sorted(variants)])}


# Chinese replies accepted by the terminal study loop.
SPOKEN = {"记得": "yes", "认识": "yes", "忘了": "no", "不认识": "no", "模糊": "unsure", "不确定": "unsure",
          "退出": "quit", "暂停": "quit", "更正": "amend"}


def study(db, args):
    last = None
    for _ in range(args.limit):
        card = store.prompt(db, args.new_limit, args.tz)
        if not card:
            print("No more reviews or new words are available now.")
            break
        hint = f" · /amend RATING for {last}" if last else ""
        try:
            while True:
                rating = input(f"Do you remember {card['word']}? [yes/no/unsure/quit · 记得/忘了/模糊{hint}] ").strip().casefold()
                parts = [SPOKEN.get(part, part) for part in rating.split()]
                rating = " ".join(parts)
                if last and len(parts) == 2 and parts[0] in ("amend", "/amend") and parts[1] in RATINGS:
                    try:
                        fixed = store.amend(db, last, parts[1], "Corrected in the terminal study session")
                        print(f"  {fixed['word']}: {fixed['previous_rating']} -> {fixed['rating']}, "
                              f"next review {fixed['due_at']}")
                    except ValueError as exc:
                        print(f"  {exc}")
                    continue
                if rating in RATINGS or rating == "quit":
                    break
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if rating == "quit":
            break
        result = store.answer(db, card["token"], rating)
        last = result["word"]
        entry = result["entry"]
        for sense in entry["meanings"]:
            print(f"  {sense['part_of_speech']}: {sense['definition']}")
            for usage in sense["usage"]:
                print(f"    {usage}")
            for example in sense["examples"]:
                print(f"    {example}")
        for ref, source in entry.get("source_glosses", {}).items():
            print(f"  GRE source ({ref}): {source['gloss']}")
            if source.get("example"):
                print(f"    {source['example']}")
        for item in entry["pronunciations"]:
            spelling = f" ({item['spelling']})" if item.get("spelling") else ""
            ipa = f" /{item['ipa']}/" if item.get("ipa") else ""
            url = f" {item['audio_url']}" if item.get("audio_url") else ""
            print(f"  {item['dialect']}{spelling}{ipa}{url}")
        if entry["comments"]:
            print(f"  Your comment: {entry['comments']}")
        print(f"  Next review {result['due_at']}\n")


def execute(args):
    command = args.command
    if command == "seed":
        with write_lock(args.data):
            return seed(args.data, args.from_dir)
    if command == "headwords":
        if args.headword_action == "set":
            with write_lock(args.data):
                return headwords.write_decision(args.data, args.word, args.kind, args.to, args.reason)
        cache = args.data / "local" / "responses.sqlite3"
        if args.headword_action in ("suspects", "verify"):
            with write_lock(args.data), closing(providers.connect_cache(cache)) as db:
                if args.headword_action == "verify" and args.fetch:
                    merriam_webster.require_checkout(args.data)
                    providers.backup_mw(db, args.data)
                providers.load_mw_archive(db, args.data, "collegiate")
                if args.headword_action == "suspects":
                    return typos.suspects(db, args.data, args.limit, args.word)
                if args.apply:
                    return typos.apply(db, args.data, args.word, args.to, args.apply, args.reason, args.fetch)
                if args.reason is not None:
                    raise ValueError("--reason is used with --apply")
                return typos.verify(db, args.data, args.word, args.to, args.fetch)
        result = headwords.scan(args.data, args.word, args.include_reviewed)
        if args.cached:
            with write_lock(args.data), closing(providers.connect_cache(cache)) as db:
                providers.load_mw_archive(db, args.data, "collegiate")
                result["cached_dictionary_misses"] = providers.cached_misses(
                    db, headwords.read_rules(args.data), args.word, args.include_reviewed)
        return result
    if command == "audit":
        return store.audit(args.data, args.sample)
    if command in ("mw-backup", "mw-migrate"):
        with write_lock(args.data), closing(
                providers.connect_cache(args.data / "local" / "responses.sqlite3")) as db:
            merriam_webster.require_checkout(args.data)
            report = {}
            if command == "mw-migrate":
                from . import legacy_mw
                report = legacy_mw.migrate(db, args.data, args.from_keys)
            return {**report, **providers.backup_mw(db, args.data)}
    if command == "pronunciations":
        if args.from_oxford_cache:
            if args.ipa_dict_dir:
                raise ValueError("--ipa-dict-dir applies to the open pronunciation import")
            return enrichment(args)
        with write_lock(args.data):
            words, _ = headwords.catalog(args.data)
            return pronunciation.import_open(
                args.data, words, wiktionary_file=args.wiktionary_file, ipa_dir=args.ipa_dict_dir,
                ipa_only=args.ipa_dict_only, full=args.full_wiktionary,
            )
    if command in ("fetch", "candidates", "curate"):
        return enrichment(args)
    if command != "build" and not args.db.is_file():
        raise ValueError("Build the SQLite database first.")
    with closing(store.connect(args.db)) as db:
        if command == "build":
            with write_lock(args.data):
                return store.build(db, args.data, args.source_fallback)
        if command == "stats":
            stats = store.stats(db, args.tz)
            if store.headwords_changed(db, args.data):
                stats["headword_rebuild_needed"] = True
            return stats
        if store.headwords_changed(db, args.data):
            raise ValueError("Vocabulary sources or headword decisions changed. Rebuild the same study database "
                             "to apply them and keep progress.")
        if command in ("next", "answer", "amend", "study", "show", "links", "audio"):
            if db.execute("PRAGMA user_version").fetchone()[0] < store.STUDY_VERSION:
                raise ValueError("Build the SQLite database with this version before studying or looking up words. "
                                 "Rebuild the same database to keep review history and comments.")
        if command == "next":
            prompt = store.prompt(db, args.new_limit, args.tz)
            if prompt is not None:
                return {"prompt": prompt}
            stats = store.stats(db, args.tz)
            if not stats["studyable"]:
                reason = "no_study_content"
            elif stats["available_new"] and stats["introduced_today"] >= args.new_limit:
                reason = "daily_new_limit"
            else:
                reason = "nothing_due"
            return {"prompt": None, "reason": reason, "stats": stats}
        if command == "answer":
            return store.answer(db, args.token, args.rating)
        if command == "amend":
            return store.amend(db, key(args.word), args.rating, args.reason)
        if command == "study":
            return study(db, args)
        if command == "export-notes":
            with write_lock(args.data):
                return store.export_notes(db, args.data)
        word = key(args.word)
        if command == "audio":
            return pronunciation.audio(args.data, store.lookup(db, word), args.dialect, args.output)
        if command == "show":
            return store.lookup(db, word)
        if command == "links":
            return store.links(db, word)
        if command == "notes":
            return store.note_history(db, word)
        return store.edit_note(db, word, sys.stdin.read() if args.stdin else args.text,
                               getattr(args, "if_version", None), args.author, args.reason,
                               append=command == "note-add")


def main():
    cli = parser()
    args = cli.parse_args()
    renamed = [
        f"MEMO_{name} → VOCAB_{name}"
        for name in ("DB", "DATA", "TZ", "MW_KEYS")
        if os.environ.get(f"MEMO_{name}") and not setting(name)
    ]
    if renamed:
        cli.error("Rename or unset legacy environment variables: " + ", ".join(renamed))
    try:
        result = execute(args)
        if args.command != "study":
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, TypeError, OSError, sqlite3.Error, ZoneInfoNotFoundError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
