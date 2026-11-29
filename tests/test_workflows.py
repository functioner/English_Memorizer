import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from english_memorizer import anki, dataset, headwords, providers, secure, store
from english_memorizer.__main__ import checked_words

KEYS = secure.MWKeys("dictionary-test-key", "thesaurus-test-key")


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
                providers.save_response(cache, provider, self.word, self.word, body, KEYS)
            ready = providers.candidates(cache, self.data, self.word, self.words[self.word], KEYS)
            mw1, mw2, _ = ready["collegiate"]["senses"]
            ts, = ready["thesaurus"]["senses"]
            decisions = {self.word: {"rows": {"gre3000:1": [mw1, mw2]},
                                     "thesaurus": {ts: [mw1]}}}
            providers.curate(cache, self.data, self.words, decisions, KEYS)
            providers.save_pronunciations(cache, self.data, self.words)
            after = providers.candidates(cache, self.data, self.word, self.words[self.word], KEYS)
            self.assertEqual(after["previous_decision"], decisions[self.word])
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            self.assertEqual(store.build(db, self.data, keys=KEYS),
                             {"words": 2, "studyable": 1, "merriam_webster": "decrypted"})
            result = store.lookup(db, self.word, KEYS)
            self.assertEqual([m["id"] for m in result["meanings"]], [mw1, mw2])
            self.assertEqual(result["meanings"][0]["examples"], ["An example."])
            self.assertEqual(result["meanings"][0]["usage"], ["Formal usage."])
            self.assertEqual(len(result["pronunciations"]), 3)
            self.assertIn("abate-gb.mp3", result["pronunciations"][0]["audio_url"])
            self.assertIn("abate-us.mp3", result["pronunciations"][-1]["audio_url"])
            self.assertEqual(store.links(db, "allay", KEYS)["incoming"], [{"word": "abate", "kind": "synonym"}])
            self.assertEqual(store.links(db, self.word, KEYS)["outgoing"][0]["in_dataset"], 0)
            self.assertEqual(store.audit(self.data, 5, KEYS)["ipa_without_audio"]["sample"], ["abate"])
            prompt = store.prompt(db, 1, "UTC", 1700000000)
            with self.assertRaisesRegex(ValueError, "locked"):
                store.answer(db, prompt["token"], "yes", 1700000000)
            self.assertEqual(store.prompt(db, 1, "UTC", 1700000000), prompt)
            self.assertEqual(store.stats(db, "UTC", 1700000000)["ratings_today"], {})
            self.assertEqual(store.answer(db, prompt["token"], "yes", 1700000000, KEYS)["entry"], result)
        stored = (self.data / "study.sqlite3").read_bytes()
        self.assertNotIn(b"make less intense", stored)
        self.assertNotIn(b"increase", stored)

    def test_quota_and_resume_count_failed_requests(self):
        error = HTTPError("https://example.invalid", 429, "quota", {}, None)
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as db:
            with patch("english_memorizer.providers.urlopen", side_effect=error) as request:
                with self.assertRaisesRegex(ValueError, "HTTP 429"):
                    providers.fetch(db, "collegiate", [self.word], 1, 1, keys=KEYS)
                self.assertTrue(providers.fetch(db, "collegiate", [self.word], 1, 1,
                                                keys=KEYS)["quota_reached"])
                self.assertEqual(request.call_count, 1)
            with patch("english_memorizer.providers.urlopen") as request:
                request.return_value.__enter__.return_value.read.return_value = '["similar"]'
                first = providers.fetch(db, "collegiate", [self.word], 1, 2, keys=KEYS)
                second = providers.fetch(db, "collegiate", [self.word], 1, 2, keys=KEYS)
                self.assertEqual((first["saved"], first["missing"], second["attempted"]), (1, 1, 0))
                self.assertIn("key=dictionary-test-key", request.call_args[0][0].full_url)
            stored = db.execute("SELECT body FROM response").fetchone()[0]
            self.assertTrue(secure.is_encrypted(stored))
            self.assertNotIn(b"similar", stored)
            self.assertEqual(providers.response_for(db, "collegiate", self.word, KEYS)[1], ["similar"])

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

    def test_phrasal_lookup_excludes_unrelated_parent_senses(self):
        response = mw_entry("run", ["move swiftly"])
        response["meta"]["stems"].append("run out")
        response["dros"] = [{"drp": "run out",
            "def": mw_entry("run out", ["become exhausted"])["def"],
        }]
        matched = providers.mw_candidates([response], "run out")
        self.assertEqual([value["definition"] for value in matched.values()], ["become exhausted"])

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
                                    [mw_entry("allay", ["calm down"])], KEYS)
            candidates = providers.candidates(cache, self.data, "allay", self.words["allay"], KEYS)
            self.assertEqual(candidates["headword_only_source_rows"], ["xatta_combined:12", "xatta_gregmat:9"])
            sense, = candidates["collegiate"]["senses"]
            providers.curate(cache, self.data, self.words, {"allay": {"rows": {"xatta_combined:12": [sense]}}}, KEYS)
            self.assertEqual(store.build(db, self.data, fallback=True, keys=KEYS)["studyable"], 2)
            self.assertEqual(store.lookup(db, "allay", KEYS)["pending_source_rows"], [])


    def test_variant_retains_cached_candidates_and_inherits_curated_sense(self):
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            providers.save_response(cache, "collegiate", "allay", "allay",
                                    [mw_entry("allay", ["calm down"])], KEYS)
            providers.save_response(cache, "collegiate", "abate", "abate", ["abated"], KEYS)
            alias_entry = providers.candidates(cache, self.data, "allay", self.words["allay"], KEYS)
            sense_id, = alias_entry["collegiate"]["senses"]
            providers.curate(cache, self.data, self.words, {
                "allay": {"rows": {"gre3000:2": [sense_id]}},
            }, KEYS)
            headwords.write_decision(self.data, "allay", "variant", "abate", "Test merge")
            words, _ = headwords.catalog(self.data)
            candidate = providers.candidates(cache, self.data, "abate", words["abate"], KEYS)
            self.assertEqual(candidate["collegiate"]["senses"][sense_id]["lookup_form"], "allay")
            self.assertEqual(candidate["evidence"]["gre3000:2"]["gloss"], "calm or ease")
            self.assertEqual(providers.cached_misses(cache, {}, None, False, KEYS),
                             [{"word": "abate", "lookup": "abate", "suggestions": ["abated"]}])
            providers.save_response(cache, "en-gb", "allay", "allay", {
                "results": [{"pronunciations": [{"phoneticNotation": "IPA", "phoneticSpelling": "əˈleɪ"}]}],
            })
            providers.save_pronunciations(cache, self.data, ["allay"])
            with closing(store.connect(self.data / "study.sqlite3")) as db:
                store.build(db, self.data, keys=KEYS)
                self.assertEqual(store.lookup(db, "abate", KEYS)["meanings"][0]["id"], sense_id)
                self.assertEqual(store.lookup(db, "abate", KEYS)["pending_source_rows"], ["gre3000:1"])
                self.assertEqual(store.lookup(db, "abate", KEYS)["pronunciations"][0]["spelling"], "allay")
                providers.curate(cache, self.data, words, {
                    "abate": {"unmatched": {"gre3000:2": "Checked again and rejected"}},
                }, KEYS)
                store.build(db, self.data, keys=KEYS)
                self.assertEqual(store.lookup(db, "abate", KEYS)["meanings"], [])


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

class Encryption(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)

    def test_round_trip_and_rejections(self):
        blob = secure.encrypt(KEYS, "définition".encode(), b"ctx")
        self.assertEqual(secure.decrypt(KEYS, blob, b"ctx").decode(), "définition")
        self.assertNotEqual(blob, secure.encrypt(KEYS, "définition".encode(), b"ctx"))
        self.assertEqual(secure.decrypt(KEYS, secure.encrypt(KEYS, b"", b"c"), b"c"), b"")
        with self.assertRaisesRegex(ValueError, "different keys"):
            secure.decrypt(secure.MWKeys("other", "keys"), blob, b"ctx")
        with self.assertRaisesRegex(ValueError, "integrity"):
            secure.decrypt(KEYS, blob, b"moved")
        tampered = bytearray(blob)
        tampered[secure.HEADER_SIZE] ^= 1
        with self.assertRaisesRegex(ValueError, "integrity"):
            secure.decrypt(KEYS, bytes(tampered), b"ctx")
        self.assertNotIn("dictionary-test-key", repr(KEYS))

    def test_key_file_environment_and_placeholder(self):
        path = self.data / "keys.json"
        path.write_text(json.dumps({"dictionary_key": " d1 ", "thesaurus_key": "t1"}))
        clean = {"MEMO_MW_KEYS": str(path), "MW_DICTIONARY_KEY": "", "MW_THESAURUS_KEY": ""}
        with patch.dict("os.environ", clean):
            self.assertEqual(tuple(secure.load_keys()), ("d1", "t1"))
            with patch.dict("os.environ", {"MW_THESAURUS_KEY": "t2"}):
                self.assertEqual(tuple(secure.load_keys()), ("d1", "t2"))
                self.assertEqual(tuple(secure.load_keys(path=path)), ("d1", "t1"))
        with patch.dict("os.environ", {**clean, "MEMO_MW_KEYS": str(self.data / "none.json")}):
            self.assertIsNone(secure.load_keys())
            with self.assertRaisesRegex(ValueError, "keys are required"):
                secure.load_keys(required=True)
        example = Path(__file__).resolve().parents[1] / "config" / "merriam-webster.example.json"
        with patch.dict("os.environ", {**clean, "MEMO_MW_KEYS": str(example)}):
            with self.assertRaisesRegex(ValueError, "placeholder"):
                secure.load_keys()

    def test_locked_build_migration_and_rekey(self):
        word = {"spellings": ["abate"], "sources": {"gre3000": [1]}, "meanings": [],
                "pronunciations": [], "relations": [], "comments": ""}
        dataset.write_shard(self.data / "words" / "a.json", {"abate": word})
        meaning = {"id": "abate:1", "definition": "make less intense", "source_rows": ["gre3000:1"]}
        dataset.write_shard(self.data / "local" / "curated" / "a.json",
                            {"abate": {"meanings": [meaning], "relations": [], "unmatched": {}}})
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            with cache:
                cache.execute("INSERT INTO response VALUES ('collegiate', 'abate', 'abate', '[]')")
            with self.assertRaisesRegex(ValueError, "mw-encrypt"):
                list(store.snapshot(self.data, keys=KEYS))
            self.assertEqual(providers.mw_encrypt(cache, self.data, KEYS),
                             {"responses": 1, "shards": 0, "legacy_shards": 1})
            self.assertEqual(secure.legacy_shards(self.data), [])
            on_disk = (self.data / "merriam-webster" / "a.enc").read_bytes()
            self.assertNotIn(b"intense", on_disk)

            new = secure.MWKeys("new-dictionary", "new-thesaurus")
            with self.assertRaisesRegex(ValueError, "--from-keys"):
                providers.mw_encrypt(cache, self.data, new)
            self.assertEqual(providers.mw_encrypt(cache, self.data, new, KEYS),
                             {"responses": 1, "shards": 1, "legacy_shards": 0})
            self.assertEqual(providers.response_for(cache, "collegiate", "abate", new)[1], [])
        with closing(store.connect(self.data / "study.sqlite3")) as db:
            locked = store.build(db, self.data)
            self.assertTrue(locked["merriam_webster"].startswith("locked"))
            self.assertEqual(store.lookup(db, "abate")["meanings"], [])
            self.assertEqual(store.build(db, self.data, keys=new)["studyable"], 1)
            self.assertEqual(store.lookup(db, "abate", new)["meanings"][0]["definition"], "make less intense")

    def test_retry_after_legacy_shard_was_written(self):
        record = {"abate": {"meanings": [], "relations": []}}
        dataset.write_shard(self.data / "local" / "curated" / "a.json", record)
        secure.write_mw_shard(self.data, "a", record, KEYS)
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as cache:
            self.assertEqual(providers.mw_encrypt(cache, self.data, KEYS)["legacy_shards"], 1)
        self.assertFalse(secure.legacy_shards(self.data))
        self.assertEqual(secure.read_mw_shard(self.data, "a", KEYS), record)

    def test_rebuild_removes_legacy_study_text_and_keeps_progress(self):
        db_path = self.data / "study.sqlite3"
        word = {"spellings": ["abate"], "sources": {"gre3000": [1]}, "meanings": [],
                "pronunciations": [], "relations": [], "comments": ""}
        dataset.write_shard(self.data / "words" / "a.json", {"abate": word})
        secret = "A legacy private definition."
        record = {"meanings": [{"id": "one", "definition": secret, "source_rows": ["gre3000:1"]}],
                  "relations": [{"kind": "synonym", "word": "private-target"}]}
        secure.write_mw_shard(self.data, "a", {"abate": record}, KEYS)
        with closing(store.connect(db_path)) as db:
            with db:
                db.execute("INSERT INTO words VALUES ('abate', ?, 1, '')", (json.dumps(record),))
                db.execute("INSERT INTO edge VALUES ('abate', 'private-target', 'synonym')")
                db.execute("INSERT INTO progress VALUES ('abate', 1, 2, 1.5, 4.2)")
        self.assertIn(secret.encode(), db_path.read_bytes())
        with closing(store.connect(db_path)) as db:
            store.build(db, self.data, keys=KEYS)
            self.assertEqual(store.lookup(db, "abate", KEYS)["meanings"][0]["definition"], secret)
            self.assertEqual(store.stats(db, "UTC")["started"], 1)
            store.build(db, self.data)
            self.assertEqual(store.stats(db, "UTC")["started"], 1)
            self.assertIsNone(store.prompt(db, 10, "UTC"))
        self.assertNotIn(secret.encode(), db_path.read_bytes())
        self.assertNotIn(b"private-target", db_path.read_bytes())

    def test_macos_metadata_files_are_ignored(self):
        dataset.write_shard(self.data / "words" / "a.json", {"abate": {}})
        (self.data / "words" / "._a.json").write_bytes(b"\x00\x05\x16\x07Mac OS X")
        (self.data / "words" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
        self.assertEqual(list(dataset.shards(self.data / "words")), ["abate"])


if __name__ == "__main__":
    unittest.main()
