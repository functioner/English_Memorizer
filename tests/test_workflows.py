import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from english_memorizer import dataset, providers, secure, store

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
