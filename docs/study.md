# Daily vocabulary review in Codex

Open this repository in Codex. In a chat for the project, say:

> Start my daily vocabulary review. Ask one word at a time, wait for my
> self-rating, and keep my progress between sessions.

Codex reads [the repository instructions](../AGENTS.md), runs the memorizer, and
shows one word without an answer. Reply **yes**, **no**, or **unsure**. After each
rating, Codex reveals the study entry and asks the next word. Say **“Pause”** to
stop, **“Show me”** to reveal without scoring, or **“Review only due words today”**
to skip new words. You can ask to add or consolidate comments in the same chat.
The database retains your reviews and any unanswered prompt.

If no study database is ready, Codex builds it from the curated dataset or the
original GRE glosses. The GRE fallback uses the pinned source files and works without
dictionary API credentials. Cards from spelling-only lists need a curated meaning
before they enter the review queue. Enrichment is a separate action.

## Use the same database from a remote host

Use a persistent checkout on your Ubuntu server and authorized SSH access from your
Codex environment. In the study chat, give Codex your actual alias and checkout path:

> Use my vocabulary database over SSH on `my-vocab-server` at
> `/home/me/English_Memorizer`. Use America/Los_Angeles for daily counts.
> Start my daily vocabulary review.

Keep using that checkout from any laptop, phone, or Codex session. The default
database is `state/memorizer.sqlite3` within the checkout. For a custom location use
the same `MEMO_DB` and `MEMO_TZ` across sessions. `--db` and `--data` can also be
placed before the subcommand. Keep provider credentials on the study host.
Curated Merriam-Webster entries (`data/English/merriam-webster/`) and the
`data/English/local/` directory are not in Git, so enrich on the study host or
copy those directories there privately.

Codex uses the JSON commands `next`, `answer`, and `stats` for the chat interaction.
For direct terminal access, the optional SSH command is:

```sh
ssh -t my-vocab-server 'cd ~/English_Memorizer && MEMO_TZ=America/Los_Angeles ./memo study'
```

## Review behavior

The study workflow follows the three-way recall and due-review model exposed by [MaiMemo’s memo-api skill](https://github.com/maimemo/memo-skills/tree/main/memo-api). For local scheduling it uses the [FSRS-6 memory model](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm#fsrs-6), which originated in MaiMemo’s DHP research. The published default weights update difficulty and stability. The application targets 90% recall for `yes` and uses shorter retry steps for `no` and `unsure`.

| Answer | Meaning | Next prompt |
| --- | --- | --- |
| `yes` | Recalled the relevant meaning | At the FSRS interval, rounded to at least one day |
| `no` | Forgot the meaning | In 10 minutes |
| `unsure` | Recall was partial or fuzzy | Within 24 hours |

Due reviews come first, oldest first. Within the daily new-word limit, each new
prompt draws randomly from all studyable words you haven't reviewed yet. After
you rebuild the same database, newly added studyable words join that pool and
your review history carries over. One outstanding prompt is shared across
terminal and chat sessions. Repeating an answer with the same token and rating
returns the reveal without recording a second review. This is a local schedule
with its own history.

## Comments and audit trail

```sh
./memo notes abandon
./memo note-add abandon --reason 'Study observation' --text 'I confuse the verb and noun.'
./memo note-set abandon --if-version 1 --author ai --reason 'Merged duplicate notes' --stdin
./memo export-notes
```

Use the current version from `notes` when replacing a comment. For multiline edits, pipe the revised text into `note-set ... --stdin`. Each revision records its author, reason, timestamp and full text. The agent can inspect earlier versions before editing. Export writes the current comment into its JSON shard, where `git diff -- data/English/words` shows the change. When both the database and the dataset independently change the same comment, export and rebuild report a conflict. Inspect the two versions and put the reconciled text in SQLite and in the shard before retrying.

Keep a copy of `state/memorizer.sqlite3` when moving servers if you want to retain the review schedule and the full comment history. SQLite’s backup API or a copy made while the tool is idle preserves the database. Also copy `data/English/merriam-webster/` and `data/English/local/`, which hold curated entries, the response cache, and pronunciations outside Git. A rebuild from the tracked JSON files alone restores the vocabulary list and exported comments, not the dictionary entries.
