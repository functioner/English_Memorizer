# English Memorizer

A local GRE vocabulary dataset and spaced-repetition tool. The checked-in dataset covers **8,216 distinct headwords** from the three requested GRE-CN lists. It records each source occurrence and leaves dictionary fields open for the enrichment workflow. The tool uses Python 3.10+ and its standard-library SQLite driver on Ubuntu or macOS.

## Start studying

From the repository root:

```sh
./memo seed
./memo build --source-fallback
./memo study
```

`seed` downloads the three pinned CSV files and prepares local GRE glosses and examples. If the server is offline, download the files elsewhere and run `./memo seed --from-dir /path/to/csvs` with the upstream filenames. `build --source-fallback` lets you study the GRE glosses while Merriam-Webster entries are being curated. Use `./memo build` for study with curated entries only. Rebuilding the same SQLite database preserves review progress and comment history.

The prompt shows the word. Answer `yes`, `no`, or `unsure` to see the study entry and record your next review. Due words come first. By default, the tool introduces at most 10 new words per day and shows up to 20 prompts per terminal session. Use `./memo study --new-limit 5 --limit 15` to change these limits and `./memo stats` to see your progress. Set `MEMO_TZ=America/Los_Angeles` for Pacific daily counts. The default is UTC.

## Dataset and enrichment

`data/English/words/` contains 26 UTF-8 JSON files with normalized headwords as object keys. Each word occupies one line, so edits and Git diffs stay localized. `data/English/sources.json` records the source revision, counts and checksums. The [data guide](docs/dataset.md) covers source repairs, provider permissions, daily collection, and sense-by-sense curation. Run `./memo audit` to see which meanings, thesaurus links, or pronunciation records still need attention.

The SQLite database, raw provider responses, GRE glosses, and enriched dictionary records are local. The dataset stores pronunciation audio URLs. The current checkout includes the headword union and the enrichment code. Merriam-Webster and Oxford data are populated by running the licensed workflows with your own credentials.

## Use from SSH or chat

Run `./memo study` from an SSH session, or have your coding agent use the JSON commands `next`, `answer`, and `stats` against the same server-side checkout. A pending prompt survives disconnects. For example, `./memo next` returns a word and a token, and `./memo answer TOKEN unsure` commits the answer and reveals the entry. The [SSH and chat guide](docs/study.md) describes connection setup, the review policy, and comment editing.

`./memo notes WORD` shows a comment and its revision history. `./memo export-notes` writes the current comments back to `data/English/words/` for review in Git. Review state and comment history stay in the SQLite database.
