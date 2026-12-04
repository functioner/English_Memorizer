# Dataset construction

> **中文说明**：词表来自 7 个公开 GRE 词表（再要你命3000、张红岩《GRE 词以类记》、
> Magoosh、佛脚词表、Xatta-Trone 和两份 Barron’s），合并去重后得到约 12,000 个词头，
> 每条原始记录都保留出处。韦氏词典数据按“抓取 → 纠错 → 对齐 → 重建”逐步加入：每天受 API
> 配额限制抓取约 1,000 个词条，由 AI 检查并纠正拼写错误，再把义项与 GRE 释义逐条对齐，重建数据库后学习卡片随之
> 更新，学习进度不受影响。韦氏数据和 API 密钥存放在私有子模块中，不公开。
>
> 词表里有拼写错误（如 conflagaration）？对 AI 说“检查这批词的拼写错误”，它会根据 GRE
> 释义和韦氏词典的拼写建议提出更正，再用韦氏词典确认正确拼写确实存在、词义吻合后才记录，
> 并附上词典链接。
>
> ⚠️ 想自己抓取韦氏数据，需要到 [dictionaryapi.com](https://dictionaryapi.com/) 申请自己的
> API 密钥，并遵守[韦氏 API 使用条款](https://dictionaryapi.com/info/terms-of-service)：仅限
> 非商业用途，遵守每日配额，自动批量查询需事先获得书面许可，存储和使用权限请向韦氏确认，
> 不要公开分享密钥或数据。见 [Daily dictionary batches](#daily-dictionary-batches)。
>
> 不考 GRE？把你自己的词表（托福、雅思、考研……）交给 AI，它会生成独立的词库和学习数据库，
> 见 [Use your own word list](#use-your-own-word-list)。想给 GRE 词库加新的公开词表，见
> [Add a source to the GRE dataset](#add-a-source-to-the-gre-dataset)。下文是英文详细说明。

## Headwords and source evidence

The inputs are the four [GRE-CN lists](https://github.com/LER0ever/GRE-CN),
every CSV in [Xatta-Trone’s word-list directory](https://github.com/Xatta-Trone/gre-words-collection/tree/6488a7d4c55d6d185be7da719a6297084a48b889/word-list),
the [Barron’s GRE Master List Anki deck](https://ankiweb.net/shared/info/224528218),
and the [Barron’s quiz CSV](https://github.com/SumoSumir/Barron-GRE-Word-Quiz/blob/3553f08169c1b750e72cd0a09c060a4896f8c501/Barron_csv_fileFull.csv).
The [manifest](../data/English/sources.json) records the pinned revisions, exact paths,
and SHA-256 digests. The [GRE-CN license](../data/English/GRE-CN-LICENSE.txt) is included.

| Source | Vocabulary records | Distinct headwords |
| --- | ---: | ---: |
| 再要你命3000 | 3,041 | 3,034 |
| 张红岩 GRE 词以类记 | 8,096 | 7,561 |
| Magoosh Flashcards | 1,020 | 1,008 |
| 佛脚词表 | 2,538 | 2,538 |
| Xatta-Trone, 16 CSVs | 34,105 | 9,572 |
| Barron’s Anki deck | 4,008 | 3,962 |
| Barron’s quiz CSV | 4,688 | 4,730 |
| Union | 57,496 | 12,075 |

- The importer preserves logical CSV row numbers, including rows containing quoted
  newlines. It skips the Zhang header and empty GRE 3000 rows. Two Magoosh rows
  have an example sentence in the headword column. Their glosses identify
  `ingratiate` (row 935) and `exonerate` (row 941).
- The 佛脚 list is decoded as GB18030. List dividers become group labels, and the
  part of speech and gloss stay together in the local evidence.
- Xatta-Trone’s directory includes individual lists and an aggregate. Every file
  keeps its own row references. The importer restores escaped accents, splits
  explicitly parenthesized alternatives, and normalizes the two aggregate
  forms `inasmuch-as` and `pass-off` to their space-separated spellings.
  Seven Xatta-Trone rows each contribute two headwords.
- Barron’s entries use stable Anki note IDs. The importer reads the deck’s headword
  and gloss fields from its SQLite collection. It strips parenthesized
  part-of-speech labels on the card fronts and keeps the corresponding notes as
  separate references. The manifest pins the embedded collection, so ZIP packaging
  can vary. Anki is unnecessary for import.
- The Barron’s quiz CSV has variable-width rows and alphabet dividers. The importer
  rejoins split glosses, restores escaped accents and spaces, and expands
  parenthesized forms. Source references point to the leading row for each gloss.

`./vocab seed` validates the manifest and rebuilds the input evidence in
`data/English/local/evidence/`. The tracked shards contain headwords and source
references. The original glosses and examples stay local. The Anki package is
read during `seed` and is not saved. Merriam-Webster records live in the private
submodule at `data/English/merriam-webster/`. IPA and audio links are stored in
`data/English/local/pronunciations/`.

### Rebuild from local inputs

Use `./vocab seed --from-dir PATH` with the four GRE-CN CSVs and
`Barron_csv_fileFull.csv` at the directory root under their exact basenames.
Put the Xatta-Trone CSVs in `PATH/word-list/` as named in the manifest and save
the official downloaded deck as `PATH/barrons.apkg`.
Users upgrading an existing study database can run `./vocab seed` followed by
`./vocab build --source-fallback` if they use source glosses. Rebuilding in the
same SQLite database preserves review dates, comments, and pending prompts.

## Review spellings before or during enrichment

The original word shards and manifest remain the record of the pinned sources.
[Headword decisions](../data/English/headwords.json) are a separate, versioned list
keyed by original spelling. Initial decisions consolidate five duplicate cards
into `ad-lib`, `cliché`, `gloss over`, `hard-bitten`, and `pretense`. The
[typo audit](#typo-audit-with-the-agent) adds corrections such as `conflagaration` →
`conflagration`. On 2026-12-04, after the first audit, that left 12,057 study
headwords. Every source record is preserved.

Ask the agent (Codex or Claude Code) **“Review questionable headwords before enrichment”** or **“Check the
dictionary misses from this batch.”** It can also investigate a particular word.
The offline scan flags similar punctuation, accents, and common spelling patterns.
The per-word scan includes nearby GRE spellings and their glosses. The optional cache
check adds existing Merriam-Webster misses and suggestions without issuing requests.

```sh
./vocab headwords scan
./vocab headwords scan 'gloss-over'
./vocab headwords scan --cached
```

Use the GRE meanings and parts of speech to verify each proposed change. A
dictionary miss or similar spelling is a lead. For example, the GRE rows for
`draft` and `draught` teach different senses, so both have study cards.

| Decision | Effect |
| --- | --- |
| `variant --to HEADWORD` | Share one card and display the original as a valid alternate spelling |
| `correction --to HEADWORD` | Study the corrected spelling and retain the original in source provenance |
| `exclude` | Omit an invalid or out-of-scope entry while retaining its source rows |
| `keep` | Record the reason for keeping a flagged spelling or distinct word |
| `reset` | Remove the decision and make the original eligible for review again |

For example, `./vocab headwords set 'gloss-over' correction --to 'gloss over' --reason 'The two source rows describe the phrasal verb'` records the rationale. A target may be a verified correction absent from the original lists. A canonical target must be active and cannot have an onward alias.

### Typo audit with the agent

Ask **“Check this batch for typos and fix them”** (or “检查这批词的拼写错误”). The agent
acts as the language model: the tool gathers evidence and checks Merriam-Webster, and
the agent judges spelling and meaning. No separate LLM API or key is needed.

```sh
./vocab headwords suspects --limit 20      # cached misses with glosses and leads
./vocab headwords verify conflagaration --to conflagration
./vocab headwords verify conflagaration --to conflagration --fetch \
  --apply correction --reason 'Both GRE rows gloss a large fire'
```

1. `suspects` lists undecided headwords whose cached Collegiate lookup has no
   matching senses. Each one shows its GRE glosses, Merriam-Webster's spelling
   suggestions, the entries it returned, and GRE headwords one edit away.
2. The agent decides whether each word is a typo, a variant, a derived form, or a
   genuine rare word, and proposes a spelling for typos and variants.
3. `verify` shows the proposed spelling's Collegiate senses next to the GRE glosses
   and whether Merriam-Webster itself suggested it. `--fetch` spends one Collegiate
   request when the spelling isn't cached yet, against the same daily quota.
4. `--apply correction` (or `variant`) records the decision only when
   Merriam-Webster has senses for the proposed spelling. It adds the dictionary link
   to the reason. Use `correction` for a misspelling, even when the right spelling is
   already a GRE headword (both rows then share its card), and `variant` only for a
   valid alternate spelling such as `demeanour`, which the card then displays.

Rare words such as `acarpous` stay as they are. Leave a suspect alone when the
glosses and the dictionary disagree or no gloss is available to compare. Decisions
land in `data/English/headwords.json`. Rebuild the study database afterwards.

New provider batches target the canonical keys. `candidates` shows all merged
source rows, previous decisions, and available cached variant senses. Existing
reviewed entries carry forward for rows the canonical decision has yet to cover.
To collect a valid alternate spelling separately, use `fetch PROVIDER --form WORD`.
Pronunciations from an alternate spelling are labeled on the same card.
Rebuild the same study database after changes. Use `./vocab build --source-fallback`
if you study the original GRE glosses. Lookups by either spelling open the same card.
Merged forms share reviews and comments, and the most recent review controls their
next due date. Comments for corrected headwords outside the original lists export to
`data/English/headword-comments.json`. The original
review events and note revisions are retained. Excluded words leave the study queue
and retain their prior history on disk. Resetting a merge restores the original card
for future study, with the previously consolidated review history still on the
canonical card.

## From dictionary fetch to study

Enrichment reaches the study queue in five steps. You can start studying before
enrichment finishes. Rebuilding the same database keeps reviews, due dates,
comments, and an unanswered prompt.

| Step | Command | What changes |
| --- | --- | --- |
| 1. Fetch | `./vocab fetch collegiate` and `./vocab fetch thesaurus` | Raw responses are saved to the private submodule. Study is unchanged. |
| 2. Audit | `./vocab headwords suspects`, then `./vocab headwords verify WORD --to SPELLING --apply correction` | Typos are corrected after Merriam-Webster confirms the spelling. Decisions go to `headwords.json`. |
| 3. Curate | `./vocab candidates --pending 20`, then `./vocab curate decisions.json` | Senses that match the GRE meanings are written to the curated shards. |
| 4. Rebuild | `./vocab build --source-fallback` (or `./vocab build` for curated entries only) | The study database loads the curated shards and keeps progress. |
| 5. Study | “Start my daily vocabulary review” or `./vocab study` | Curated words show dictionary senses. Words without curation keep their GRE glosses. |

Where each kind of data lives:

![Where data lives: raw lookups and curated senses in the private submodule, headwords and the spelling decisions the typo audit records in the public repository, and GRE glosses, pronunciations, the quota ledger, and the study database on the study host](images/data-flow.svg)

- **Fetch** works through headwords alphabetically and skips archived lookups.
  It spends quota but never changes study. [Daily dictionary batches](#daily-dictionary-batches)
- **Audit** follows every batch. The Collegiate fetch reports `typo_suspects`, and the
  agent corrects typos only after Merriam-Webster confirms the spelling. Corrected
  words then curate under the right spelling. Usually no quota is needed.
  [Typo audit with the agent](#typo-audit-with-the-agent)
- **Curate** uses archived responses and spends no quota. Ask the agent to
  “curate the next batch.” Curation is the slow step, so take it a batch at a time.
  [Curate meanings and relationships](#curate-meanings-and-relationships)
- **Rebuild** after each curation batch or headword decision. `next` refuses to run
  when headword decisions have changed and the database needs a rebuild. A rebuild
  waits while a fetch holds the data lock.
- **Study** after a rebuild:
  - Words you have studied keep their schedule and show the curated senses at
    their next reveal.
  - Words that come only from spelling lists join the random new-word pool once
    curated.
  - A spelling later merged into another headword shares that card. An excluded
    word leaves the queue and keeps its history.

Back up each fetch or curation batch by pushing the private asset commit, then
the updated submodule pin. [Back up an enrichment batch](#back-up-an-enrichment-batch)

A typical day:

```sh
./vocab fetch collegiate --limit 1000 --delay 2
./vocab fetch thesaurus --limit 1000 --delay 2
./vocab candidates --pending 20      # review, then write decisions.json
./vocab curate decisions.json
./vocab build --source-fallback
```

## Daily dictionary batches

Merriam-Webster requires written approval for automated queries. Confirm the applicable storage and use rights for the collection workflow with the provider. Its published non-commercial quota is 1,000 queries per reference work per day, with up to two reference works. This tool uses the Collegiate Dictionary and Collegiate Thesaurus. [Merriam-Webster API terms](https://dictionaryapi.com/info/terms-of-service)

Set up the [private asset checkout](#private-merriam-webster-storage) before
fetching. With the applicable permissions, keep both keys in `keys.json` in the
private submodule (format: `config/merriam-webster.example.json`), or set an
environment variable for each reference you plan to fetch. `MW_DICTIONARY_KEY`
and `MW_THESAURUS_KEY` take precedence over the file. Run batches manually.

```sh
./vocab fetch collegiate --limit 200
./vocab fetch thesaurus --limit 200
./vocab candidates --pending 20
```

At 1,000 lookups per reference per day, a first pass over the roughly 12,000 study
headwords takes about 13 days, with both references fetched in parallel. Retries
with `--query` count against the same quota.

Each completed request is staged in `local/responses.sqlite3` until it is saved to the private checkout. A batch also saves completed requests if a later request fails. Run `./vocab mw-backup` to recover staged results after an interrupted batch, or resume fetching to save them automatically. Future batches skip archived lookups, including spelling suggestions and misses. The rolling 24-hour cap defaults to 1,000 attempts per work, counts failed attempts, and stays in the local SQLite database. Set `--daily-limit` to match your agreement and other usage. Requests are spaced one second apart by default. Use `--delay SECONDS` to slow a batch further. Use `--word WORD --refresh` or `--word WORD --query PROVIDER_SPELLING` to retry a lookup. Check the provider spelling and its senses before accepting an alternate lookup. Merriam-Webster keys entries without diacritics, so `fetch` sends `blasé` as `blase` and matches senses the same way; the study headword keeps its accent.

### Private Merriam-Webster storage

With SSH access to the private asset repository, initialize the submodule from
the main checkout. If the old folder already contains Merriam-Webster files,
follow the migration instructions below first.

```sh
git submodule update --init -- data/English/merriam-webster
```

The main repository tracks the submodule URL and a pinned commit. Curated
headwords beginning with `a` are in `data/English/merriam-webster/a.json`.
Original API results are under `responses/collegiate/` and
`responses/thesaurus/` within that checkout. Both use lettered JSON files keyed
by word. `./vocab candidates WORD` reads archived results without spending
quota. `./vocab build` with your usual options loads curated data into the study
database. The submodule also tracks `keys.json` with your API keys in the
format of `config/merriam-webster.example.json`, and the tool reads the keys
from it. Request history and study state stay
on the study host.

### Back up an enrichment batch

Enrich from one checkout so batches and the quota ledger stay together. From
the repository root, switch the asset checkout from the pinned commit to
its `main` branch before a new batch. If you have an interrupted batch or
uncommitted asset changes, finish backing them up before switching versions.

```sh
asset=data/English/merriam-webster
git -C "$asset" switch main
git -C "$asset" pull --ff-only origin main
```

After fetching or curating, flush any pending responses and check which files
changed. `mw-backup` writes the JSON files on disk. The private push is what
backs them up on GitHub.

```sh
./vocab mw-backup
git -C "$asset" status --short
```

Stage only the changed asset shards. The paths below are examples for a batch
that changed both an `a` curation shard and an `a` dictionary response shard.
Use the actual paths from `git status`, including any new shards.

```sh
git -C "$asset" add -- a.json responses/collegiate/a.json
git -C "$asset" diff --cached --stat
git -C "$asset" commit -m "Back up Merriam-Webster enrichment batch"
git -C "$asset" push origin main
```

After the private push succeeds, publish the new pin from the main checkout.
The staged diff here should show the submodule commit changing.

```sh
git add -- "$asset"
git diff --cached --submodule=short -- "$asset"
git commit -m "Update Merriam-Webster asset revision"
git push origin main
```

On a study host, pull the updated main checkout, run
`git submodule update --init -- data/English/merriam-webster`, and rebuild the
same study database with your usual options. [Moving to a new study host](study.md#move-to-a-new-study-host)

### Migrate older Merriam-Webster data

If an older checkout has an ignored `data/English/merriam-webster/` directory,
move it to `data/English/local/merriam-webster-old/` before upgrading to the
submodule checkout. Initialize the submodule, then copy the old folder’s
lettered `.json` and `.enc` files into it.
If a JSON shard already exists there, merge its word entries with the older
copy and review any conflicts before saving. Keep the old folder until you
verify the migrated assets and push them to the private repository.

Run `./vocab mw-backup` to move readable Merriam-Webster responses from the old
SQLite cache into the submodule. If you have encrypted records or old JSON
shards in `local/curated/`, run `./vocab mw-migrate` instead. For encrypted data,
use both original keys or supply `--from-keys PATH` with the original keys in
the example config format. The command saves the readable assets and archives
the old shard files in `data/English/local/merriam-webster-legacy/`. Both
commands keep the local request log and any Oxford responses.

Rebuild the same study database afterward with `./vocab build` or
`./vocab build --source-fallback`, whichever you normally use. Rebuilding
preserves progress and comment history. If `build` reports that the study
database contains legacy entries, put the original encrypted `.enc` shards back
in `data/English/merriam-webster/`, run `./vocab mw-migrate`, and rebuild.

## Curate meanings and relationships

Inspect a word with `./vocab candidates WORD`. The result shows the original GRE rows, Merriam-Webster dictionary and thesaurus sense IDs, examples, notes, labels, and any previous decision. Match each source gloss against the definitions and part of speech. A source row may need several dictionary senses, and several rows may share a sense. Include a sense only when it covers content in the supplied lists. Keep unrelated senses out of the decision. Match thesaurus senses to the accepted dictionary senses by meaning and part of speech.

Xatta-Trone CSVs supply spellings alone. When a word also has a gloss source,
curate against those glosses. For a Xatta-Trone-only word, use one spelling-only
row to anchor the relevant common dictionary senses. That word enters the study
queue after a meaning is curated. The other spelling-only rows remain attached
as provenance.

Save decisions as a JSON object keyed by word. Replace the example IDs below with the actual IDs from `candidates`.

```json
{
  "abandon": {
    "rows": {"gre3000:1": ["DICTIONARY_SENSE_A", "DICTIONARY_SENSE_B"]},
    "thesaurus": {"THESAURUS_SENSE_C": ["DICTIONARY_SENSE_B"]},
    "unmatched": {}
  }
}
```

Apply with `./vocab curate decisions.json`. Each word in the file replaces the previous decision for that word. Include prior matches that still apply. For a missing meaning, leave the row pending or add the row reference to `unmatched` with a reason. If a row has several meanings and only some match, use both `rows` and `unmatched` for that reference. Use an empty thesaurus mapping after reviewing a fetched result with zero relevant matches. Omit the mapping when review is pending.

The dataset retains one object per selected meaning with its original source references. It also retains scoped synonyms, antonyms, related words, near antonyms, and phrases. `./vocab links WORD` walks both outgoing and incoming links after a build. Related terms outside the GRE union remain edges without study cards.

## Use your own word list

The tool works with any vocabulary list. Keep the list in its own data folder,
outside this repository, and give it its own study database.

![Study your own word list](images/custom-list.svg)

Ask the agent: **“Set up my IELTS list for study”** (or **“帮我把这个词表换成学习词库”**)
and give it the file. It writes these files, then builds and starts study. To do it by
hand, create two folders of letter-keyed JSON files under a data root such as
`~/vocab-data/ielts`.

`words/m.json` lists each headword and its source rows. The source name is yours to
choose, and the row numbers point to lines in your original list:

```json
{
  "mitigate": {"spellings": ["mitigate"], "sources": {"ielts": [2]}, "meanings": [], "pronunciations": [], "relations": [], "comments": ""}
}
```

`local/evidence/m.json` holds the gloss for each source row:

```json
{
  "mitigate": {"ielts:2": {"gloss": "v. 减轻，缓和", "example": "Trees mitigate the heat."}}
}
```

Every headword needs an entry in `local/evidence/` with at least one gloss. The build
names any headword that is missing one. Then build and study with the same
`--data` and `--db` every time, or set `VOCAB_DATA` and `VOCAB_DB`:

```sh
export VOCAB_DATA=~/vocab-data/ielts VOCAB_DB=~/vocab-data/ielts/study.sqlite3
./vocab pronunciations           # optional: IPA and recording links
./vocab build --source-fallback
./vocab study
```

Rebuild after editing the list. Reviews and comments carry over for words that stay.
Headword review (`headwords scan`) works the same way. Merriam-Webster enrichment is
optional. Put your API keys in `merriam-webster/keys.json` inside the custom data
root. Explicit credential overrides still apply. If you share a key across
data roots, account for usage across all of them since each root has its own
quota ledger.
Keep a personal list out of this public repository.

## Add a source to the GRE dataset

The GRE dataset only accepts sources that are pinned and verifiable. `seed` rebuilds
every headword from the sources in [the manifest](../data/English/sources.json) and
rejects a headword that no source supports. To add a published list:

1. Add an importer in `src/vocab_builder/dataset.py` next to the existing ones. It
   should keep the source's own row numbers as references and keep glosses and
   examples in the local evidence.
2. Record the source URL, pinned revision, path, and SHA-256 digest in the manifest.
3. Run `./vocab seed`, then `./vocab headwords scan` to review new spellings, and rebuild
   the study database. Existing reviews and comments are kept.
4. Add the source to the table in [Headwords and source evidence](#headwords-and-source-evidence)
   and its credit and license where required.

New words then flow through the usual fetch, curate, and rebuild steps. A one-off word
that no published list contains belongs in your own list instead.

## British and American pronunciation

The default import uses Wiktionary’s IPA and Wikimedia Commons recordings. It fills
British and American IPA gaps with the corresponding `ipa-dict` wordlists.
The import retains links to Wiktionary entries, Commons file pages, and the pinned
`ipa-dict` revision. Commons file pages carry the individual recording licenses.
[Wiktextract pronunciation format](https://github.com/tatuylonen/wiktextract#pronunciation)
· [Commons reuse terms](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia)
· [IPA wordlist credits and licenses](https://github.com/open-dict-data/ipa-dict#credits)

```sh
./vocab pronunciations
./vocab build --source-fallback
./vocab audit --sample 3
```

The default command downloads a pinned pronunciation index derived from Kaikki
and the two IPA wordlists. The index is about 29 MB and contains links to human
recordings. The importer keeps IPA and audio separate when their dialects differ
or the match is unclear. The audit reports UK and US IPA and human audio coverage
independently. [Wiktionary pronunciation index](https://huggingface.co/datasets/Reza2kn/wiktionary-ipa-audio-en)

Only pronunciations for the study vocabulary are saved, as letter-keyed JSON
shards under the Git-ignored `data/English/local/pronunciations/` directory.
Audio plays from Commons links. The repository does not store the download
files or the recordings.

Use `./vocab pronunciations --full-wiktionary` to stream the larger Kaikki dump
for additional pronunciations and recordings. The compressed download is roughly
3 GB. Use `--wiktionary-file PATH` for a local JSONL or JSONL.gz copy. The
`--ipa-dict-only` option uses the two IPA wordlists and keeps previously imported
Wiktionary records. Use `--ipa-dict-dir PATH` to read local `en_UK.txt` and
`en_US.txt` inputs. [Kaikki downloads](https://kaikki.org/dictionary/rawdata.html)

Existing licensed Oxford responses are still usable via
`./vocab pronunciations --from-oxford-cache`. That command preserves the open data.

To request a recording, use `./vocab audio WORD --dialect en-gb` or
`--dialect en-us` after rebuilding. The command returns human recording links
when available. With the optional `espeak-ng` executable installed, it can
generate a labeled synthetic WAV for a missing recording. WAV files are created
only on request and default to the ignored `local/pronunciation-audio/`
directory. The synthesizer speaks the word as written and can choose a different
reading for homographs. [eSpeak NG voices](https://github.com/espeak-ng/espeak-ng/blob/master/docs/languages.md)
Install it with `brew install espeak-ng` on macOS or `sudo apt install espeak-ng` on Ubuntu.

`./vocab audit` also counts words with incomplete or unmatched meaning coverage and pending thesaurus review. Use it after every curation batch. A successful fetch alone establishes availability for review. Full GRE coverage requires checking the meaning of every source row.
