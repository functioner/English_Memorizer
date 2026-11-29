# English Memorizer

A local GRE vocabulary dataset and spaced-repetition tool. The checked-in dataset preserves **12,075 source headwords** from GRE-CN, the Xatta-Trone collection, and two Barron’s lists. Reviewed spelling decisions give **12,070 study headwords** while keeping the original source references. The tool needs only Python 3.9 or newer and its standard library, so it runs unchanged on Ubuntu and macOS.

## Start studying in Codex

Open this checkout as a Codex project and say **“Start my daily vocabulary review.”**
Codex handles setup, asks one word at a time, and records your replies. Say **“Pause,”**
**“How did I do today?”** or **“Remember that I confuse this word with …”** as needed.
For a remote study database, give Codex your SSH host alias and checkout path once
in the study chat. [Codex study guide](docs/study.md)

For direct terminal use, the equivalent first-time setup is:

```sh
./memo seed
./memo build --source-fallback
./memo study
```

`seed` downloads the pinned CSVs and Barron’s Anki package. For offline setup,
use the [source layout](docs/dataset.md#rebuild-from-local-inputs) with `./memo seed --from-dir`.
Words whose only sources are spelling lists become studyable after dictionary curation. Use
`./memo build` to study only curated entries. Rebuilding the same database preserves
reviews and comments. Set `MEMO_TZ=America/Los_Angeles` for Pacific daily counts.

## Dataset and enrichment

Ask Codex to **“Review questionable headwords before enrichment”** to check spelling variants and cached dictionary misses. Codex compares the source glosses and records evidence-backed corrections, consolidations, or exclusions. [Headword workflow](docs/dataset.md#review-spellings-before-or-during-enrichment)

`data/English/words/` contains 26 UTF-8 JSON files with normalized headwords as object keys. Each word occupies one line, so edits and Git diffs stay localized. `data/English/sources.json` records the source revision, counts and checksums. The [data guide](docs/dataset.md) covers source repairs, provider permissions, daily collection, and sense-by-sense curation. Run `./memo audit` to see which meanings, thesaurus links, or pronunciation records still need attention.

The SQLite database, raw provider responses, GRE glosses, and Oxford pronunciation records are local. The dataset stores pronunciation audio URLs. The current checkout includes the headword union and the enrichment code. Merriam-Webster and Oxford data are populated by running the licensed workflows with your own credentials.

### Merriam-Webster keys and encrypted entries

Copy [config/merriam-webster.example.json](config/merriam-webster.example.json) to `config/merriam-webster.json` and fill in your Collegiate Dictionary and Collegiate Thesaurus keys. Git ignores that file, so never force-add it. Run `chmod 600 config/merriam-webster.json` so other accounts on the machine cannot read it. `MW_DICTIONARY_KEY` and `MW_THESAURUS_KEY` override the file, and `MEMO_MW_KEYS` points to a key file elsewhere.

The provider cache, curated shards, and Merriam-Webster records in the study
database are encrypted with a key derived from both API keys. The binary shards
are ignored by Git. Transfer them privately to your other authorized machines.
If you upgrade a database created by an earlier version, rebuild it in place
to preserve progress and replace its vocabulary index. If you rotate provider
keys, re-encrypt the cache and shards with `./memo mw-encrypt --from-keys OLD.json`
and rebuild with the new keys. [Storage and migration details](docs/dataset.md)

### macOS

The built-in `/usr/bin/python3` (3.9) and Homebrew's `python3` both work. To choose an interpreter, set `MEMO_PYTHON`, for example `MEMO_PYTHON=/usr/bin/python3 ./memo stats`. If downloads fail certificate checks under a python.org build, the tool falls back to the macOS system CA bundle. Running that build's `Install Certificates.command` also fixes it. Shard loading ignores Finder's `.DS_Store` and the AppleDouble `._*` files that macOS archives and external drives produce.

## Reviews and comments

The memorizer uses `yes`, `no`, and `unsure` ratings. Due words come first, and the
daily limit defaults to 10 new words. A pending prompt survives disconnects. The
study guide explains how Codex runs sessions and how to use the terminal interface.
[Study workflow](docs/study.md)

You can ask Codex to add a comment, consolidate past comments, or export the latest
comments back to the JSON dataset. Review state and comment revision history live in
the local SQLite database.
