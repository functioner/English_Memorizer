# English Memorizer

A local GRE vocabulary dataset and spaced-repetition tool. The checked-in dataset preserves **12,075 source headwords** from GRE-CN, the Xatta-Trone collection, and two Barron’s lists. Reviewed spelling decisions give **12,070 study headwords** while keeping the original source references. The tool needs only Python 3.9 or newer and its standard library, so it runs unchanged on Ubuntu and macOS.

## Start studying in Codex

Open this checkout as a Codex project and say **“Start my daily vocabulary review.”**
Codex handles setup, asks one word at a time, and records your replies. Say **“Pause,”**
**“How did I do today?”** or **“Remember that I confuse this word with …”** as needed.
For a remote study database, give Codex your SSH host alias and checkout path once
in the study chat. [Codex study guide](docs/study.md)
When moving the database to a different machine, follow the
[study host migration checklist](docs/study.md#move-to-a-new-study-host).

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

The SQLite database, GRE glosses, and pronunciation records stay local. The pronunciation importer uses Wiktionary, Wikimedia Commons audio links, and `ipa-dict`. Merriam-Webster supplies curated meanings and thesaurus entries. [Pronunciation setup](docs/dataset.md#british-and-american-pronunciation)

### Private Merriam-Webster data

The private `data/English/merriam-webster/` submodule holds readable JSON for
downloaded dictionary and thesaurus responses and curated entries. To get the
assets on this machine, use a GitHub SSH identity with access and run:

```sh
git submodule update --init -- data/English/merriam-webster
```

Run `./memo build` after updating the submodule, or use your usual
`./memo build --source-fallback` to include GRE source glosses. The fallback
also works without submodule access. Back up new batches by pushing the private
asset commit first, then committing and pushing the new submodule pin here.
[Backup commands](docs/dataset.md#back-up-an-enrichment-batch) · [Older-cache migration](docs/dataset.md#migrate-older-merriam-webster-data)

Set `MW_DICTIONARY_KEY` or `MW_THESAURUS_KEY` for the reference you fetch,
or enter your keys in an ignored copy of
[the example config](config/merriam-webster.example.json).
`MEMO_MW_KEYS` points to a config elsewhere. If that local config is missing,
the tool uses the backup copy `keys.json` in the private submodule, so a new
host gets the keys with `git submodule update --init`. Curation, builds, and
study use checked-out records without API credentials. Never commit the keys to
this public repository or paste them into chat.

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
