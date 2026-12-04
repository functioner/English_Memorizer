import base64
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from vocab_builder import anki, dataset, headwords, legacy_mw, merriam_webster as mw
from vocab_builder import pronunciation, providers, store
from vocab_builder.__main__ import checked_words, execute, main, parser

# Fixtures created by the previous EMMW1 writer with the test keys below.
LEGACY_SHARD = base64.b64decode(
    "RU1NVzFH5eb+01557rIW1cWAYv6JqKgtM4W2CHbuUPzFGNskf7h0WtYVm13QcwWgWiX5MltlAr5BAOUfKptpeK73sNDln7PrB"
    "FWzLLA8jkuPl9GRGcGlzb3cKqHgRacCmLHk1TPWkiAniQfiFEdMUPtrHgcI86qBSHWN7PBPpy36GncUgmDRZtmbjqm/cDwkk+r+"
    "8gR6uz29GnyckIangGpooFzPPJxs9co+/q4U+GZzmwcqjlWfHNcH"
)
LEGACY_RESPONSE = base64.b64decode(
    "RU1NVzFH5eb+01557g4O0Cu3W54eLTfE3OghKydeScl8rKH8aZOswn0t9fR1eFNWoyaEcrxUNqVfLVTopC2VHIrH2cghVzN57BlgR9PmmFU="
)


def mw_entry(word, definitions, edges=None):
    senses = []
    for idx, definition in enumerate(definitions, 1):
        sense = {
            "sn": str(idx),
            "dt": [
                ["text", "{bc}" + definition],
                ["vis", [{"t": "{it}An example.{/it}"}]],
                ["uns", [[["text", "Formal usage."]]]],
            ],
        }
        if edges and idx == 1:
            sense.update(edges)
        senses.append([["sense", sense]])
    return {"meta": {"id": word + ":1", "stems": [word]}, "fl": "verb",
            "def": [{"sseq": senses}]}


class Workflows(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.word = "abate"
        self.words = {}
        for idx, word in enumerate(["abate", "allay"], 1):
            self.words[word] = {
                "spellings": [word], "sources": {"gre3000": [idx]}, "meanings": [],
                "pronunciations": [], "relations": [], "comments": "",
            }
        dataset.write_shard(self.data / "words" / "a.json", self.words)
        dataset.write_shard(self.data / "local" / "evidence" / "a.json", {
            "abate": {"gre3000:1": {"gloss": "reduce in intensity"}},
            "allay": {"gre3000:2": {"gloss": "calm or ease"}},
        })

    def test_mw_batch_archives_partial_results_and_fresh_checkout_reuses_them(self):
        body = [mw_entry(self.word, ["reduce in intensity"])]
        args = parser().parse_args(["--data", str(self.data), "fetch", "collegiate"])

        def interrupted(db, provider, *args, **kwargs):
            providers.save_response(db, provider, self.word, self.word, body)
            providers.save_response(db, provider, "allay", "allay", ["alloy"])
            raise ValueError("simulated batch error")

        with patch.object(providers, "fetch", side_effect=interrupted):
            with self.assertRaisesRegex(ValueError, "simulated batch error"):
                execute(args)

        archive = mw.directory(self.data) / "responses" / "collegiate" / "a.json"
        self.assertEqual(dataset.load(archive)[self.word], {"query": self.word, "body": body})
        with closing(providers.connect_cache(self.data / "local" / "responses.sqlite3")) as cache:
            self.assertEqual(cache.execute("SELECT count(*) FROM response").fetchone()[0], 0)
        with closing(providers.connect_cache(self.data / "fresh.sqlite3")) as new_cache:
            providers.load_mw_archive(new_cache, self.data)
            self.assertEqual(providers.response_for(new_cache, "collegiate", self.word), (self.word, body))
            with patch.object(providers, "request_settings") as settings:
                self.assertEqual(providers.fetch(new_cache, "collegiate", [self.word], 1, 1)["attempted"], 0)
                settings.assert_not_called()
            self.assertEqual(providers.cached_misses(new_cache, {}, None, False)[0]["suggestions"], ["alloy"])

    def test_custom_fetch_uses_its_own_credentials(self):
        default = self.data / "default" / "keys.json"
        dataset.write_shard(default, {"dictionary_key": "default-test-key"})
        custom = mw.directory(self.data) / "keys.json"
        args = parser().parse_args(["--data", str(self.data), "fetch", "collegiate", "--limit", "1"])
        overrides = {"VOCAB_MW_KEYS": "", "MW_DICTIONARY_KEY": ""}
        with patch.dict("os.environ", overrides), patch.object(mw, "DEFAULT_CONFIG", default), patch.object(
            providers, "urlopen"
        ) as request:
            with self.assertRaisesRegex(ValueError, "Set MW_DICTIONARY_KEY"):
                execute(args)
            request.assert_not_called()

            dataset.write_shard(custom, {"dictionary_key": "custom-test-key"})
            request.return_value.__enter__.return_value.read.return_value = "[]"
            report = execute(args)
            self.assertEqual((report["attempted"], report["typo_suspects"]), (1, 1))
            self.assertIn("headwords suspects", report["next_step"])
            self.assertIn("key=custom-test-key", request.call_args.args[0].full_url)

    def test_fetch_delay_rejects_nonfinite_values(self):
        for value in ("inf", "1e999", "nan", "-1"):
            with self.subTest(value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser().parse_args(["fetch", "collegiate", "--delay", value])
        self.assertEqual(parser().parse_args(["fetch", "collegiate", "--delay", "0"]).delay, 0)
        self.assertEqual(parser().parse_args(["fetch", "collegiate", "--delay", "0.5"]).delay, 0.5)

    def test_mw_backup_retries_without_clearing_quota_or_oxford_cache(self):
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            providers.reserve(cache, "thesaurus", 1)
            providers.save_response(cache, "thesaurus", self.word, self.word, [])
            providers.save_response(cache, "en-gb", self.word, self.word, {"results": []})
            with patch.object(providers, "write_shard", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    providers.backup_mw(cache, self.data)
            self.assertEqual(providers.response_for(cache, "thesaurus", self.word), (self.word, []))
            self.assertEqual(providers.backup_mw(cache, self.data)["responses_written"], 1)
            self.assertEqual(providers.backup_mw(cache, self.data)["responses_written"], 0)
            self.assertFalse(providers.reserve(cache, "thesaurus", 1))
            self.assertEqual(providers.response_for(cache, "en-gb", self.word), (self.word, {"results": []}))

    def test_curated_senses_and_dialect_audio_round_trip(self):
        thesaurus = mw_entry(self.word, ["make less intense"], {
            "syn_list": [[{"wd": "allay"}]], "ant_list": [[{"wd": "increase"}]],
        })
        collegiate = mw_entry(self.word, ["make less intense", "deduct from an amount", "put an end to"])
        british = {"results": [{"lexicalEntries": [{"entries": [{"pronunciations": [
            {"phoneticNotation": "IPA", "phoneticSpelling": "əˈbeɪt",
             "audioFile": "https://example.invalid/abate-gb.mp3"},
            {"phoneticNotation": "IPA", "phoneticSpelling": "əˈbeit"},
        ]}]}]}]}
        american = {"results": [{"pronunciations": [
            {"phoneticNotation": "IPA", "phoneticSpelling": "əˈbeɪt",
             "audioFile": "https://example.invalid/abate-us.mp3"},
        ]}]}
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            for provider, body in (("thesaurus", [thesaurus]), ("collegiate", [collegiate]),
                                   ("en-gb", british), ("en-us", american)):
                providers.save_response(cache, provider, self.word, self.word, body)
            ready = providers.candidates(cache, self.data, self.word, self.words[self.word])
            mw1, mw2, _ = ready["collegiate"]["senses"]
            ts, = ready["thesaurus"]["senses"]
            decisions = {self.word: {"rows": {"gre3000:1": [mw1, mw2]},
                                     "thesaurus": {ts: [mw1]}}}
            providers.curate(cache, self.data, self.words, decisions)
            providers.save_pronunciations(cache, self.data, self.words)
            after = providers.candidates(cache, self.data, self.word, self.words[self.word])
            self.assertEqual(after["previous_decision"], decisions[self.word])
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            self.assertEqual(store.build(db, self.data),
                             {"words": 2, "studyable": 1, "merriam_webster": "local"})
            result = store.lookup(db, self.word)
            self.assertEqual([m["id"] for m in result["meanings"]], [mw1, mw2])
            self.assertEqual(result["meanings"][0]["examples"], ["An example."])
            self.assertEqual(result["meanings"][0]["usage"], ["Formal usage."])
            self.assertEqual(len(result["pronunciations"]), 3)
            self.assertIn("abate-gb.mp3", result["pronunciations"][0]["audio_url"])
            self.assertIn("abate-us.mp3", result["pronunciations"][-1]["audio_url"])
            self.assertEqual(store.links(db, "allay")["incoming"], [{"word": "abate", "kind": "synonym"}])
            self.assertEqual(store.links(db, self.word)["outgoing"][0]["in_dataset"], 0)
            self.assertEqual(store.audit(self.data, 5)["ipa_without_audio"]["sample"], ["abate"])
            prompt = store.prompt(db, 1, "UTC", 1700000000)
            self.assertEqual(store.answer(db, prompt["token"], "yes", 1700000000)["entry"], result)
            stored = db.execute("SELECT payload FROM words WHERE word = ?", (self.word,)).fetchone()[0]
            self.assertEqual(json.loads(stored)["meanings"][0]["definition"], "make less intense")
        shard = self.data / "merriam-webster" / "a.json"
        self.assertIn('\n  "abate"', shard.read_text())
        self.assertEqual(dataset.load(shard)[self.word]["meanings"][0]["definition"], "make less intense")

    def test_accented_headwords_query_merriam_webster_without_diacritics(self):
        entry = {"meta": {"id": "blase", "stems": ["blase"]}, "hwi": {"hw": "bla*sé"}, "fl": "adjective",
                 "def": [{"sseq": [[["sense", {"dt": [["text", "{bc}bored"]]}]]]}]}
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as db, patch.dict(
            "os.environ", {"MW_DICTIONARY_KEY": "dictionary-test-key", "MW_THESAURUS_KEY": ""}
        ), patch("vocab_builder.providers.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps([entry])
            providers.fetch(db, "collegiate", ["blasé"], 1, 1)
            self.assertIn("/collegiate/json/blase?", request.call_args[0][0].full_url)
            lookup, body = providers.response_for(db, "collegiate", "blasé")
        self.assertEqual(lookup, "blase")
        self.assertTrue(providers.mw_candidates(body, lookup))
        self.assertTrue(providers.mw_candidates(body, "blasé"))
        cliche = {**entry, "meta": {"id": "cliche", "stems": ["cliche"]}, "hwi": {"hw": "cli*ché"},
                  "uros": [{"ure": "cli*ché", "fl": "adjective"}]}
        self.assertTrue(providers.mw_candidates([cliche], "cliché"))

    def test_typo_audit_lists_suspects_and_records_only_verified_corrections(self):
        self.words["abtae"] = {**self.words["abate"], "sources": {"gre3000": [3]}}
        dataset.write_shard(self.data / "words" / "a.json", self.words)
        dataset.write_shard(mw.directory(self.data) / "responses" / "collegiate" / "a.json", {
            "abate": {"query": "abate", "body": [mw_entry("abate", ["reduce in intensity"])]},
            "abtae": {"query": "abtae", "body": ["abate", "abated"]},
        })
        run = lambda *argv: execute(parser().parse_args(["--data", str(self.data), "headwords", *argv]))
        found = run("suspects")["suspects"]
        self.assertEqual([(s["word"], s["dictionary_suggestions"][0], s["list_neighbors"]) for s in found],
                         [("abtae", "abate", ["abate"])])

        checked = run("verify", "abtae", "--to", "abate")
        self.assertTrue(checked["verified"] and checked["suggested_by_dictionary"])
        self.words["abate-ment"] = {**self.words["abate"], "sources": {"gre3000": [4]}}
        dataset.write_shard(self.data / "words" / "a.json", self.words)
        archive = mw.directory(self.data) / "responses" / "collegiate" / "a.json"
        dataset.write_shard(archive, {**dataset.load(archive), "abate-ment": {
            "query": "abate-ment", "body": [mw_entry("abatement", ["the act of abating"])]}})
        self.assertTrue(run("verify", "abate-ment", "--to", "abatement")["verified"])
        self.assertFalse(headwords.read_rules(self.data))
        with self.assertRaisesRegex(ValueError, "Add --fetch"):
            run("verify", "abtae", "--to", "abait", "--apply", "correction", "--reason", "Test")

        with patch.dict("os.environ", {"MW_DICTIONARY_KEY": "dictionary-test-key"}), patch.object(
            providers, "urlopen"
        ) as request:
            request.return_value.__enter__.return_value.read.return_value = '["abate"]'
            with self.assertRaisesRegex(ValueError, "no senses for 'abait'$"):
                run("verify", "abtae", "--to", "abait", "--fetch", "--apply", "correction", "--reason", "Test")
            self.assertEqual(request.call_count, 1)
        self.assertFalse(headwords.read_rules(self.data))

        applied = run("verify", "abtae", "--to", "abate", "--apply", "variant", "--reason", "Same gloss.")
        rule = headwords.read_rules(self.data)["abtae"]
        self.assertEqual((rule["kind"], rule["target"]), ("variant", "abate"))
        self.assertIn("merriam-webster.com/dictionary/abate", rule["reason"])
        self.assertEqual(applied["decision"]["study_headwords"], 3)
        self.assertEqual([s["word"] for s in run("suspects")["suspects"]], ["abate-ment"])

    def test_quota_and_resume_count_failed_requests(self):
        error = HTTPError("https://example.invalid", 429, "quota", {}, None)
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as db, patch.dict(
            "os.environ", {"MW_DICTIONARY_KEY": "dictionary-test-key", "MW_THESAURUS_KEY": ""}
        ):
            with patch("vocab_builder.providers.urlopen", side_effect=error) as request:
                with self.assertRaisesRegex(ValueError, "HTTP 429"):
                    providers.fetch(db, "collegiate", [self.word], 1, 1)
                self.assertTrue(providers.fetch(db, "collegiate", [self.word], 1, 1)["quota_reached"])
                self.assertEqual(request.call_count, 1)
            with patch("vocab_builder.providers.urlopen") as request:
                request.return_value.__enter__.return_value.read.return_value = '["similar"]'
                first = providers.fetch(db, "collegiate", [self.word], 1, 2)
                second = providers.fetch(db, "collegiate", [self.word], 1, 2)
                self.assertEqual((first["saved"], first["missing"], second["attempted"]), (1, 1, 0))
                self.assertIn("key=dictionary-test-key", request.call_args[0][0].full_url)
            stored = db.execute("SELECT body FROM response").fetchone()[0]
            self.assertEqual(json.loads(stored), ["similar"])
            self.assertIsInstance(stored, str)
            self.assertEqual(providers.response_for(db, "collegiate", self.word)[1], ["similar"])

    def test_prompt_answer_rebuild_and_comment_conflict(self):
        path = self.data / "study.sqlite3"
        now = 1700000000
        with closing(store.connect(path)) as db:
            store.build(db, self.data, fallback=True)
            prompt = store.prompt(db, 1, "UTC", now)
        word = prompt["word"]
        with closing(store.connect(path)) as db:
            self.assertEqual(store.prompt(db, 1, "UTC", now), prompt)
            reviewed = store.answer(db, prompt["token"], "no", now)
            self.assertEqual(reviewed, store.answer(db, prompt["token"], "no", now))
            self.assertIsNone(store.prompt(db, 1, "UTC", now + 599))
            self.assertEqual(store.prompt(db, 1, "UTC", now + 600)["word"], word)
            store.edit_note(db, word, "Original observation.", 0, "learner", "Initial")
            with self.assertRaisesRegex(ValueError, "Comment changed"):
                store.edit_note(db, word, "Stale edit.", 0, "ai", "Merge")
            store.edit_note(db, word, "Consolidated observation.", 1, "ai", "Merge")
            self.assertEqual(store.export_notes(db, self.data), {"exported": 1})
            store.build(db, self.data, fallback=True)
            self.assertEqual(store.stats(db, "UTC", now)["introduced_today"], 1)
            self.assertEqual(len(store.note_history(db, word)["history"]), 2)
            store.edit_note(db, word, "DB edit.", 2, "learner", "Revision")
            file = self.data / "words" / "a.json"
            words = dataset.load(file)
            words[word]["comments"] = "Dataset edit."
            dataset.write_shard(file, words)
            with self.assertRaisesRegex(ValueError, "Comment conflict"):
                store.export_notes(db, self.data)
            with self.assertRaisesRegex(ValueError, "Comment conflict"):
                store.build(db, self.data, fallback=True)
            self.assertEqual(store.lookup(db, word)["comments"], "DB edit.")

    def test_terminal_slash_amend_preserves_the_current_prompt(self):
        path = self.data / "study.sqlite3"
        with closing(store.connect(path)) as db:
            store.build(db, self.data, fallback=True)
        args = parser().parse_args(["--data", str(self.data), "--db", str(path), "study"])
        with patch("builtins.input", side_effect=["yes", "/amend no", "quit"]) as prompt, redirect_stdout(io.StringIO()):
            execute(args)
        self.assertIn("/amend RATING", prompt.call_args_list[1].args[0])
        self.assertEqual(prompt.call_args_list[1], prompt.call_args_list[2])
        with closing(store.connect(path)) as db:
            review = db.execute("SELECT word, rating FROM review").fetchone()
            pending = db.execute("SELECT word FROM pending").fetchone()
            self.assertEqual(review["rating"], "no")
            self.assertNotEqual(review["word"], pending["word"])

    def test_amend_replays_history_with_the_corrected_rating(self):
        now = 1700000000
        day = 86400
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            store.build(db, self.data, fallback=True)
            with self.assertRaisesRegex(ValueError, "no recorded rating"):
                store.amend(db, "abate", "no", now=now)
            first = store.prompt(db, 2, "UTC", now)
            store.answer(db, first["token"], "unsure", now)
            word = first["word"]
            second = store.prompt(db, 2, "UTC", now + 2 * day)
            self.assertEqual(second["word"], word)
            store.answer(db, second["token"], "yes", now + 2 * day)
            with self.assertRaisesRegex(ValueError, "already yes"):
                store.amend(db, word, "yes", now=now + 2 * day)

            amended = store.amend(db, word, "no", "Thought I knew it", now=now + 2 * day + 60)
            self.assertEqual((amended["previous_rating"], amended["rating"]), ("yes", "no"))
            # Same schedule as if "no" had been the answer at the time.
            from vocab_builder.schedule import next_review
            expected = next_review(next_review(None, "unsure", now) | {"reviewed": now}, "no", now + 2 * day)
            progress = db.execute("SELECT * FROM progress WHERE word = ?", (word,)).fetchone()
            self.assertEqual(progress["due"], expected["due"])
            self.assertAlmostEqual(progress["stability"], expected["stability"])
            ratings = [r[0] for r in db.execute("SELECT rating FROM review WHERE word = ? ORDER BY reviewed", (word,))]
            self.assertEqual(ratings, ["unsure", "no"])
            log = db.execute("SELECT previous, rating, reason FROM review_amendment").fetchall()
            self.assertEqual([tuple(row) for row in log], [("yes", "no", "Thought I knew it")])
            self.assertEqual(store.stats(db, "UTC", now + 2 * day + 60)["ratings_today"], {"no": 1})
            # Amending back restores the original schedule exactly.
            store.amend(db, word, "yes", now=now + 2 * day + 120)
            original = next_review(next_review(None, "unsure", now) | {"reviewed": now}, "yes", now + 2 * day)
            self.assertEqual(db.execute("SELECT due FROM progress WHERE word = ?", (word,)).fetchone()[0],
                             original["due"])

    def test_phrasal_lookup_excludes_unrelated_parent_senses(self):
        response = mw_entry("run", ["move swiftly"])
        response["meta"]["stems"].append("run out")
        response["dros"] = [{"drp": "run out",
            "def": mw_entry("run out", ["become exhausted"])["def"],
        }]
        matched = providers.mw_candidates([response], "run out")
        self.assertEqual([value["definition"] for value in matched.values()], ["become exhausted"])

    def test_random_new_words_include_additions_after_rebuild(self):
        now = 1700000000
        with closing(store.connect(self.data / "study.sqlite3")) as db, closing(
                store.connect(self.data / "other.sqlite3")) as other:
            for connection in (db, other):
                store.build(connection, self.data, fallback=True)

            # Give the same two eligible rows opposite random rankings.
            ranks = iter((0, 1))
            db.create_function("random", 0, lambda: next(ranks))
            other_ranks = iter((1, 0))
            other.create_function("random", 0, lambda: next(other_ranks))
            pending = store.prompt(db, 3, "UTC", now)
            self.assertNotEqual(store.prompt(other, 3, "UTC", now)["word"], pending["word"])

            self.words["appease"] = {
                **self.words["allay"], "spellings": ["appease"], "sources": {"gre3000": [3]},
            }
            dataset.write_shard(self.data / "words" / "a.json", self.words)
            evidence_path = self.data / "local" / "evidence" / "a.json"
            evidence = dataset.load(evidence_path)
            evidence["appease"] = {"gre3000:3": {"gloss": "pacify"}}
            dataset.write_shard(evidence_path, evidence)
            store.build(db, self.data, fallback=True)

            self.assertEqual(store.prompt(db, 3, "UTC", now), pending)
            store.answer(db, pending["token"], "yes", now)
            # Two candidates in the first draw, one in the second.
            ranks = iter((1, 0, 0))
            remaining = []
            for _ in range(2):
                prompt = store.prompt(db, 3, "UTC", now)
                remaining.append(prompt["word"])
                store.answer(db, prompt["token"], "yes", now)
            self.assertCountEqual(remaining, self.words.keys() - {pending["word"]})

    def test_headword_merge_preserves_reviews_comments_and_both_source_rows(self):
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            store.build(db, self.data, fallback=True)
            first = store.prompt(db, 2, "UTC", 1700000000)
            store.answer(db, first["token"], "yes", 1700000000)
            second = store.prompt(db, 2, "UTC", 1700000001)
            store.answer(db, second["token"], "unsure", 1700000001)
            store.edit_note(db, "allay", "Old note on the spelling.", 0, "learner", "Personal note")
            headwords.write_decision(self.data, "allay", "variant", "abate", "Test merge")
            self.assertTrue(store.headwords_changed(db, self.data))
            store.build(db, self.data, fallback=True)
            self.assertFalse(store.headwords_changed(db, self.data))
            entry = store.lookup(db, "allay")
            self.assertEqual(entry["word"], "abate")
            self.assertEqual(entry["spellings"], ["abate", "allay"])
            self.assertEqual(entry["sources"], {"gre3000": [1, 2]})
            self.assertEqual(set(entry["source_glosses"]), {"gre3000:1", "gre3000:2"})
            stats = store.stats(db, "UTC", 1700000001)
            self.assertEqual(stats["introduced_today"], 1)
            self.assertEqual(stats["ratings_today"], {"unsure": 1, "yes": 1})
            self.assertEqual(db.execute("SELECT reviewed FROM progress WHERE word = 'abate'").fetchone()[0],
                             1700000001)
            self.assertEqual(store.answer(db, first["token"], "yes", 1700000001)["word"], "abate")
            store.build(db, self.data, fallback=True)
            notes = store.note_history(db, "allay")
            self.assertEqual(notes["text"], "Old note on the spelling.")
            self.assertEqual(notes["headword_history"][0]["author"], "learner")
        self.assertEqual(checked_words(self.data, ["abate", "allay"])[1], ["abate"])

    def test_correction_to_new_key_and_exclusion(self):
        headwords.write_decision(self.data, "abate", "correction", "abating", "Test correction")
        headwords.write_decision(self.data, "allay", "exclude", None, "Test out-of-scope row")
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            self.assertEqual(store.build(db, self.data, fallback=True)["studyable"], 1)
            entry = store.lookup(db, "abate")
            self.assertEqual(entry["word"], "abating")
            self.assertEqual(entry["spellings"], ["abating"])
            self.assertEqual(entry["headword_forms"]["abate"]["sources"], {"gre3000": [1]})
            with self.assertRaisesRegex(ValueError, "excluded"):
                store.lookup(db, "allay")
            store.edit_note(db, "abate", "Note on the corrected word.", 0, "learner", "Personal note")
            self.assertEqual(store.export_notes(db, self.data)["exported"], 1)
        self.assertEqual(headwords.comment_overrides(self.data), {"abating": "Note on the corrected word."})
        self.assertEqual(set(dataset.shards(self.data / "words")), {"abate", "allay"})
        headwords.write_decision(self.data, "allay", "reset", None, None)
        self.assertEqual(checked_words(self.data, None)[1], ["abating", "allay"])

    def test_spelling_only_rows_need_one_curated_sense_and_never_leak_into_fallback(self):
        self.words["abate"]["sources"]["xatta_combined"] = [11]
        self.words["allay"]["sources"] = {"xatta_combined": [12], "xatta_gregmat": [9]}
        dataset.write_shard(self.data / "words" / "a.json", self.words)
        dataset.write_shard(self.data / "local" / "evidence" / "a.json", {
            "abate": {"gre3000:1": {"gloss": "reduce in intensity"},
                      "xatta_combined:11": {"headword_only": True}},
            "allay": {"xatta_combined:12": {"headword_only": True},
                      "xatta_gregmat:9": {"headword_only": True}},
        })
        with closing(store.connect(self.data / "study.sqlite3")) as db, closing(
                providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            self.assertEqual(store.build(db, self.data, fallback=True)["studyable"], 1)
            abate = store.lookup(db, "abate")
            self.assertEqual(abate["pending_source_rows"], ["gre3000:1"])
            self.assertEqual(set(abate["source_glosses"]), {"gre3000:1"})
            self.assertEqual(store.lookup(db, "allay")["source_glosses"], {})
            providers.save_response(cache, "collegiate", "allay", "allay",
                                    [mw_entry("allay", ["calm down"])])
            candidates = providers.candidates(cache, self.data, "allay", self.words["allay"])
            self.assertEqual(candidates["headword_only_source_rows"], ["xatta_combined:12", "xatta_gregmat:9"])
            sense, = candidates["collegiate"]["senses"]
            providers.curate(cache, self.data, self.words, {"allay": {"rows": {"xatta_combined:12": [sense]}}})
            self.assertEqual(store.build(db, self.data, fallback=True)["studyable"], 2)
            self.assertEqual(store.lookup(db, "allay")["pending_source_rows"], [])


    def test_variant_retains_cached_candidates_and_inherits_curated_sense(self):
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            providers.save_response(cache, "collegiate", "allay", "allay",
                                    [mw_entry("allay", ["calm down"])])
            providers.save_response(cache, "collegiate", "abate", "abate", ["abated"])
            alias_entry = providers.candidates(cache, self.data, "allay", self.words["allay"])
            sense_id, = alias_entry["collegiate"]["senses"]
            providers.curate(cache, self.data, self.words, {
                "allay": {"rows": {"gre3000:2": [sense_id]}},
            })
            headwords.write_decision(self.data, "allay", "variant", "abate", "Test merge")
            words, _ = headwords.catalog(self.data)
            candidate = providers.candidates(cache, self.data, "abate", words["abate"])
            self.assertEqual(candidate["collegiate"]["senses"][sense_id]["lookup_form"], "allay")
            self.assertEqual(candidate["evidence"]["gre3000:2"]["gloss"], "calm or ease")
            self.assertEqual(providers.cached_misses(cache, {}, None, False),
                             [{"word": "abate", "lookup": "abate", "suggestions": ["abated"]}])
            providers.save_response(cache, "en-gb", "allay", "allay", {
                "results": [{"pronunciations": [{"phoneticNotation": "IPA", "phoneticSpelling": "əˈleɪ"}]}],
            })
            providers.save_pronunciations(cache, self.data, ["allay"])
            with closing(store.connect(self.data / "study.sqlite3")) as db:
                store.build(db, self.data)
                self.assertEqual(store.lookup(db, "abate")["meanings"][0]["id"], sense_id)
                self.assertEqual(store.lookup(db, "abate")["pending_source_rows"], ["gre3000:1"])
                self.assertEqual(store.lookup(db, "abate")["pronunciations"][0]["spelling"], "allay")
                providers.curate(cache, self.data, words, {
                    "abate": {"unmatched": {"gre3000:2": "Checked again and rejected"}},
                })
                store.build(db, self.data)
                self.assertEqual(store.lookup(db, "abate")["meanings"], [])


class PronunciationImport(unittest.TestCase):
    def test_compact_index_separates_recordings_with_different_accents(self):
        location = "https://upload.wikimedia.org/wikipedia/commons/transcoded/a/ab/En-us-abate.oga/"
        item = {"word": "abate", "lang_code": "en", "ipa": "əˈbeɪt", "ipa_tags": ["UK", "US"],
                "audio_tags": ["US"], "audio_url": location + "En-us-abate.oga.mp3",
                "ipa_audio_pairing": "entry-level-dialect-tag-match"}
        recorded, british = pronunciation.read_index([json.dumps(item)], {"abate"})["abate"]
        self.assertEqual((recorded["dialect"], recorded["ipa"]), ("en-us", "əˈbeɪt"))
        self.assertTrue(recorded["audio_source_url"].endswith("/File:En-us-abate.oga"))
        self.assertEqual((british["dialect"], british["audio_url"]), ("en-gb", None))
        item["ipa_tags"] = ["UK"]
        recorded, british = pronunciation.read_index([json.dumps(item)], {"abate"})["abate"]
        self.assertIsNone(recorded["ipa"])
        self.assertEqual(british["ipa"], "əˈbeɪt")

    def test_wiktionary_audio_and_ipa_fallbacks_round_trip(self):
        url = "https://upload.wikimedia.org/wikipedia/commons/0/0a/sample.ogg"
        word = {"spellings": ["record"], "sources": {"gre3000": [1]}, "meanings": [],
                "pronunciations": [], "relations": [], "comments": ""}
        sounds = [
            {"tags": ["UK"], "ipa": "/ˈɹɛkɔːd/"},
            {"tags": ["UK"], "audio": "En-uk-record.ogg", "ogg_url": url},
            {"tags": ["US"], "ipa": "/ˈɹɛkɚd/"},
            {"tags": ["US"], "ipa": "/ɹɪˈkɔɹd/"},
            {"tags": ["US"], "audio": "En-us-record.ogg", "ogg_url": url.replace("sample", "other")},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            dataset.write_shard(path / "words" / "r.json", {"record": word})
            dataset.write_shard(path / "words" / "a.json", {"alone": {**word, "spellings": ["alone"]}})
            raw = path / "wikt.jsonl"
            raw.write_text("\n".join(json.dumps({"word": "record", "lang_code": lang, "sounds": sounds})
                                     for lang in ("fr", "en")) + "\n")
            for source in ("en_UK.txt", "en_US.txt"):
                (path / source).write_text("record\t/rɛk/\nalone\t/əˈləʊn/\n", encoding="utf-8")
            report = pronunciation.import_open(path, {"record": word, "alone": word},
                                               wiktionary_file=raw, ipa_dir=path)
            self.assertEqual(report["with_human_audio"], 1)
            self.assertEqual(report["with_british_ipa"], 2)
            self.assertEqual(report["files"], 2)
            with closing(store.connect(path / "study.sqlite3")) as db:
                store.build(db, path)
                entry = store.lookup(db, "record")
                gb, *us = entry["pronunciations"]
                self.assertEqual(gb["audio_ipa_match"], "same-entry-unique-dialect")
                self.assertEqual(gb["audio_url"], url)
                self.assertEqual({v["ipa"] for v in us}, {"ˈɹɛkɚd", "ɹɪˈkɔɹd", None})
                self.assertTrue(all(v["source"] == "Wiktionary" for v in (gb, *us)))
                self.assertEqual(pronunciation.audio(path, entry, "en-gb")["kind"], "human")
                self.assertEqual({v["source"] for v in store.lookup(db, "alone")["pronunciations"]},
                                 {"ipa-dict"})
            pronunciation.import_open(path, {"record": word, "alone": word}, ipa_dir=path, ipa_only=True)
            self.assertEqual(dataset.shards(path / "local" / "pronunciations")["record"]["en-gb"][0], gb)

    def test_synthetic_audio_is_generated_on_request_and_labeled(self):
        def synthesize(command, **options):
            self.assertEqual(options["input"], "allay")
            self.assertEqual(command[2], "en-us")
            Path(command[4]).write_bytes(b"RIFFtestWAVE")

        with tempfile.TemporaryDirectory() as directory, patch(
                "vocab_builder.pronunciation.shutil.which", return_value="/fake/espeak-ng"), patch(
                "vocab_builder.pronunciation.subprocess.run", side_effect=synthesize):
            data = Path(directory)
            result = pronunciation.audio(data, {"word": "allay", "pronunciations": []}, "en-us")
            self.assertEqual(result["kind"], "synthetic")
            self.assertEqual(Path(result["path"]).read_bytes(), b"RIFFtestWAVE")


class SourceImport(unittest.TestCase):
    def test_barrons_quiz_recovers_wrapped_glosses_and_alternate_spellings(self):
        data = (
            '"",Barron GRE word list - A,\n'
            '"aerie(aery,eyrie,eyry)",,nest of a bird,\n'
            '"",of prey\n'
            '"",Barron GRE word list - F,\n'
            '"facade(fa\\c{c}ade)",front of a building\n'
            'fuss:,make nervous,\n'
        )
        records = list(dataset.barrons_quiz_rows(data.encode()))
        self.assertEqual([(ident, word) for ident, word, _ in records], [
            (2, "aerie"), (2, "aery"), (2, "eyrie"), (2, "eyry"),
            (5, "facade"), (5, "façade"), (6, "fuss"),
        ])
        self.assertEqual(records[3][2]["gloss"], "nest of a bird of prey")
        self.assertEqual(records[5][2]["original_headword"], r"facade(fa\c{c}ade)")

    def test_fojiao_metadata_and_xatta_alternatives(self):
        fojiao = "单词,词性,释义\nList1,,\n abate ,v.,减轻\nList41-43自主背诵,,\nList41,,\nallay,v.,平息"
        self.assertEqual(list(dataset.gre_cn_rows("fojiao", fojiao.encode("gb18030"))), [
            (3, "abate", {"gloss": "v. 减轻", "list": "List1"}),
            (6, "allay", {"gloss": "v. 平息", "list": "List41"}),
        ])
        items = list(dataset.xatta_rows("xatta_gre4700", b"entree(entr\\'ee)\n\npass_off\n"))
        self.assertEqual([(n, word) for n, word, _ in items], [(1, "entree"), (1, "entrée"), (3, "pass off")])
        self.assertEqual(items[0][2]["original_headword"], "entree(entr\\'ee)")

    def test_anki_note_ids_and_duplicate_senses_survive_package_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            collection_path = Path(directory) / anki.COLLECTION
            with closing(sqlite3.connect(collection_path)) as db, db:
                db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, flds TEXT)")
                db.executemany("INSERT INTO notes VALUES (?, ?)", [
                    (12, "attribute (n)\x1fA quality"),
                    (15, "attribute (v)\x1fAssign to a cause"),
                    (16, "gloss over\x1fTreat lightly"),
                ])
            package = io.BytesIO()
            with ZipFile(package, "w") as archive:
                archive.write(collection_path, anki.COLLECTION)
                archive.writestr("../unrelated", "ignored")
            items = list(anki.rows(anki.collection_bytes(package.getvalue())))
            self.assertEqual([(n, word) for n, word, _ in items], [
                (12, "attribute"), (15, "attribute"), (16, "gloss over"),
            ])
            self.assertEqual(items[1][2]["original_headword"], "attribute (v)")
            self.assertEqual(items[1][2]["gloss"], "Assign to a cause")

    def test_seed_adds_pinned_sources_and_preserves_existing_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            sample = {"spellings": ["abate"], "sources": {"gre3000": [1]}, "meanings": [],
                      "pronunciations": [], "relations": [], "comments": "Keep this note."}
            dataset.write_shard(data / "words" / "a.json", {"abate": sample})
            old_source = {"sha256": "digest", "records": 1}
            old = {"revision": dataset.REVISION, "words": 1, "sources": {"gre3000": old_source}}
            dataset.atomic_text(data / "sources.json", dataset.dump(old))
            refreshed = {
                "abate": {**sample, "sources": {"gre3000": [1], "fojiao": [15]}, "comments": ""},
                "allay": {**sample, "spellings": ["allay"], "sources": {"fojiao": [16]}, "comments": ""},
            }
            expanded = {**old, "words": 2, "sources": {**old["sources"], "fojiao": {"records": 2}}}
            with patch.object(dataset, "read_sources", return_value=(refreshed, {}, expanded)):
                self.assertEqual(dataset.seed(data, None), expanded)
            updated = dataset.shards(data / "words")
            self.assertEqual(updated["abate"]["comments"], "Keep this note.")
            self.assertEqual(updated["abate"]["sources"], {"gre3000": [1], "fojiao": [15]})

class MerriamWebsterStorage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)

    def test_fetch_credentials_are_independent(self):
        path = self.data / "keys.json"
        path.write_text(json.dumps({"dictionary_key": " d1 ", "thesaurus_key": "YOUR-THESAURUS-KEY"}))
        clean = {"VOCAB_MW_KEYS": str(path), "MW_DICTIONARY_KEY": "", "MW_THESAURUS_KEY": ""}
        with patch.dict("os.environ", clean):
            self.assertEqual(mw.api_keys(("collegiate",)), {"collegiate": "d1"})
            with self.assertRaisesRegex(ValueError, "MW_THESAURUS_KEY"):
                mw.api_keys(("thesaurus",))
            with patch.dict("os.environ", {"MW_THESAURUS_KEY": "t2"}):
                self.assertEqual(mw.api_keys(("thesaurus",)), {"thesaurus": "t2"})
                with self.assertRaisesRegex(ValueError, "MW_THESAURUS_KEY"):
                    mw.api_keys(("thesaurus",), path)

    def test_settings_come_from_vocab_environment_variables(self):
        legacy = {f"MEMO_{name}": "legacy-value" for name in ("DB", "DATA", "TZ", "MW_KEYS")}
        with patch.dict("os.environ", legacy, clear=True), patch("sys.argv", ["vocab", "stats"]), patch(
            "vocab_builder.__main__.execute"
        ) as run:
            with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit):
                main()
            for name in legacy:
                self.assertIn(f"{name} → {name.replace('MEMO_', 'VOCAB_')}", stderr.getvalue())
            self.assertNotIn("legacy-value", stderr.getvalue())
            run.assert_not_called()

            with patch.dict("os.environ", {
                "VOCAB_DB": "new.sqlite3", "VOCAB_DATA": "/new/data",
                "VOCAB_TZ": "Europe/Berlin", "VOCAB_MW_KEYS": "new-keys.json",
            }), redirect_stdout(io.StringIO()):
                run.return_value = {}
                main()
            args = run.call_args.args[0]
            self.assertEqual(args.db, Path("new.sqlite3"))
            self.assertEqual(args.data, Path("/new/data"))
            self.assertEqual(args.tz, "Europe/Berlin")

    def test_keys_come_from_the_private_asset_repository(self):
        self.assertEqual(mw.DEFAULT_CONFIG, mw.directory(dataset.DATA) / "keys.json")
        private = self.data / "keys.json"
        private.write_text(json.dumps({"dictionary_key": "private-d", "thesaurus_key": "private-t"}))
        clean = {"VOCAB_MW_KEYS": "", "MW_DICTIONARY_KEY": "", "MW_THESAURUS_KEY": ""}
        with patch.dict("os.environ", clean), patch.object(mw, "DEFAULT_CONFIG", private):
            self.assertEqual(mw.api_keys(("thesaurus",)), {"thesaurus": "private-t"})
            with patch.dict("os.environ", {"MW_DICTIONARY_KEY": "env-d"}):
                self.assertEqual(mw.api_keys(("collegiate",)), {"collegiate": "env-d"})

    def test_curated_shards_skip_credentials_file(self):
        asset = mw.directory(self.data)
        asset.mkdir()
        (asset / "keys.json").write_text('{"dictionary_key": "test-key"}')
        records = {"abate": {"senses": []}}
        mw.write_curated(asset / "a.json", records)
        self.assertEqual(mw.curated(self.data), records)

    def test_migrate_legacy_cache_and_shard_and_rebuild_in_place(self):
        data = self.data
        data_path = mw.directory(data) / "a.enc"
        dataset.atomic_bytes(data_path, LEGACY_SHARD)
        keys = data / "legacy-keys.json"
        keys.write_text(json.dumps({"dictionary_key": "dictionary-test-key",
                                    "thesaurus_key": "thesaurus-test-key"}))
        wrong_keys = data / "wrong-keys.json"
        wrong_keys.write_text(json.dumps({"dictionary_key": "other", "thesaurus_key": "keys"}))
        word = {"spellings": ["abate"], "sources": {"gre3000": [1]}, "meanings": [],
                "pronunciations": [], "relations": [], "comments": ""}
        dataset.write_shard(data / "words" / "a.json", {"abate": word})
        with closing(providers.connect_cache(data / "cache.sqlite3")) as cache:
            with cache:
                cache.execute("INSERT INTO response VALUES ('collegiate', 'abate', 'abate', ?)",
                              (LEGACY_RESPONSE,))
                cache.execute("INSERT INTO request_log VALUES ('collegiate', 11)")
            with self.assertRaisesRegex(ValueError, "mw-migrate"):
                providers.response_for(cache, "collegiate", "abate")
            with self.assertRaisesRegex(ValueError, "mw-migrate"):
                list(store.snapshot(data))
            with self.assertRaisesRegex(ValueError, "original dictionary and thesaurus"):
                legacy_mw.migrate(cache, data, wrong_keys)
            self.assertEqual(data_path.read_bytes(), LEGACY_SHARD)
            self.assertFalse((mw.directory(data) / "a.json").exists())
            self.assertEqual(legacy_mw.migrate(cache, data, keys),
                             {"responses": 1, "shards": 1, "archived": 1})
            self.assertEqual(providers.response_for(cache, "collegiate", "abate")[1], ["similar"])
            self.assertEqual(cache.execute("SELECT attempted FROM request_log").fetchone()[0], 11)
            self.assertEqual(legacy_mw.migrate(cache, data), {"responses": 0, "shards": 0, "archived": 0})

        self.assertEqual((data / "local" / "merriam-webster-legacy" / "a.enc").read_bytes(), LEGACY_SHARD)
        self.assertEqual(dataset.load(mw.directory(data) / "a.json")["abate"]["meanings"][0]["definition"],
                         "make less intense")
        with closing(store.connect(data / "study.sqlite3")) as db:
            with db:
                db.execute("PRAGMA user_version = 1")
                db.execute("INSERT INTO words VALUES ('abate', ?, 1, '')", (LEGACY_SHARD,))
                db.execute("INSERT INTO progress VALUES ('abate', 1, 2, 1.5, 4.2)")
                db.execute("INSERT INTO note VALUES ('abate', 'Keep this', '', 1)")
            self.assertEqual(store.build(db, data)["studyable"], 1)
            self.assertEqual(store.lookup(db, "abate")["meanings"][0]["definition"], "make less intense")
            self.assertEqual(store.stats(db, "UTC")["started"], 1)
            self.assertEqual(store.note_history(db, "abate")["text"], "Keep this")

    def test_plaintext_legacy_shard_can_be_retried_without_keys(self):
        record = {"abate": {"meanings": [], "relations": []}}
        dataset.write_shard(self.data / "local" / "curated" / "a.json", record)
        mw.write_curated(mw.directory(self.data) / "a.json", record)
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            self.assertEqual(legacy_mw.migrate(cache, self.data)["archived"], 1)
        self.assertEqual(mw.curated(self.data), record)

    def test_macos_metadata_files_are_ignored(self):
        dataset.write_shard(self.data / "words" / "a.json", {"abate": {}})
        (self.data / "words" / "._a.json").write_bytes(b"\x00\x05\x16\x07Mac OS X")
        (self.data / "words" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
        self.assertEqual(list(dataset.shards(self.data / "words")), ["abate"])


if __name__ == "__main__":
    unittest.main()
