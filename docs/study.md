# Study over SSH or in chat

Use a persistent checkout on the Ubuntu server so every session sees the same SQLite database. From a laptop or phone with access to the server:

```sh
ssh -t my-vocab-server 'cd ~/English_Memorizer && MEMO_TZ=America/Los_Angeles ./memo study'
```

For chat, give your agent the SSH host alias and checkout path when you authorize the connection. Tell it to follow the [repository instructions](../AGENTS.md). The agent needs shell execution and working SSH access to invoke the commands. Use the same `MEMO_DB` and `MEMO_TZ` in every session if you override the defaults. The default database is `state/memorizer.sqlite3` within the checkout. `--db` and `--data` can be placed before the subcommand to use other paths.

## Review behavior

The study workflow follows the three-way recall and due-review model exposed by [MaiMemo’s memo-api skill](https://github.com/maimemo/memo-skills/tree/main/memo-api). For local scheduling it uses the [FSRS-6 memory model](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm#fsrs-6), which originated in MaiMemo’s DHP research. The published default weights update difficulty and stability. The application targets 90% recall for `yes` and uses shorter retry steps for `no` and `unsure`.

| Answer | Meaning | Next prompt |
| --- | --- | --- |
| `yes` | Recalled the relevant meaning | At the FSRS interval, rounded to at least one day |
| `no` | Forgot the meaning | In 10 minutes |
| `unsure` | Recall was partial or fuzzy | Within 24 hours |

The due queue is ordered oldest first and new words have a stable order across rebuilds. One outstanding prompt is shared across terminal and chat sessions. Repeating an answer with the same token and rating returns the reveal without recording a second review. This is a local schedule with its own history.

## Comments and audit trail

```sh
./memo notes abandon
./memo note-add abandon --reason 'Study observation' --text 'I confuse the verb and noun.'
./memo note-set abandon --if-version 1 --author ai --reason 'Merged duplicate notes' --stdin
./memo export-notes
```

Use the current version from `notes` when replacing a comment. For multiline edits, pipe the revised text into `note-set ... --stdin`. Each revision records its author, reason, timestamp and full text. The agent can inspect earlier versions before editing. Export writes the current comment into its JSON shard, where `git diff -- data/English/words` shows the change. When both the database and the dataset independently change the same comment, export and rebuild report a conflict. Inspect the two versions and put the reconciled text in SQLite and in the shard before retrying.

Keep a copy of `state/memorizer.sqlite3` when moving servers if you want to retain the review schedule and the full comment history. SQLite’s backup API or a copy made while the tool is idle preserves the database. A rebuild from the JSON files alone restores vocabulary and exported comments.
