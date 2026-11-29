import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from english_memorizer import dataset, providers, store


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
                with cache:
                    cache.execute("INSERT INTO response VALUES (?, ?, ?, ?)",
                                  (provider, self.word, self.word, json.dumps(body)))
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
            self.assertEqual(store.build(db, self.data), {"words": 2, "studyable": 1})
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

    def test_quota_and_resume_count_failed_requests(self):
        error = HTTPError("https://example.invalid", 429, "quota", {}, None)
        with closing(providers.connect_cache(self.data / "cache.sqlite3")) as db:
            with patch.dict("os.environ", {"MW_DICTIONARY_KEY": "test"}), patch(
                "english_memorizer.providers.urlopen", side_effect=error,
            ) as request:
                with self.assertRaisesRegex(ValueError, "HTTP 429"):
                    providers.fetch(db, "collegiate", [self.word], 1, 1)
                self.assertTrue(providers.fetch(db, "collegiate", [self.word], 1, 1)["quota_reached"])
                self.assertEqual(request.call_count, 1)
            with patch.dict("os.environ", {"MW_DICTIONARY_KEY": "test"}), patch(
                "english_memorizer.providers.urlopen",
            ) as request:
                request.return_value.__enter__.return_value.read.return_value = '["similar"]'
                first = providers.fetch(db, "collegiate", [self.word], 1, 2)
                second = providers.fetch(db, "collegiate", [self.word], 1, 2)
                self.assertEqual((first["saved"], first["missing"], second["attempted"]), (1, 1, 0))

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


if __name__ == "__main__":
    unittest.main()
