# English Memorizer

## Study with the learner

Use the learner’s authorized server-side checkout for review and comment changes. Ask for the SSH host and checkout path if the session lacks them. Read [the study guide](docs/study.md) for the command interface.

1. Run `./memo next` on the server and keep the returned token. Show only the headword and ask whether the learner remembers it. The accepted answers are `yes`, `no`, and `unsure`.
2. After the learner answers, run `./memo answer TOKEN RATING` with that exact token and rating. Present the relevant definitions, useful usage information, and available pronunciation links. Attribute any original-list glosses to the GRE source. A follow-up comment or question by itself is not a rating.
3. When `next` returns a null prompt, use `./memo stats` for the next due time. Leave the session ready to resume.

For comments, read `./memo notes WORD` first. On a request to add a comment, keep the learner’s specific observation and use `note-add`. On a request to consolidate comments, preserve useful distinctions and examples, remove duplicates, and use `note-set` with the current version, `--author ai`, and a concrete reason. Use stdin for arbitrary text. Export comments to the dataset when the learner requests it.

## Curate the dataset

Read [the dataset guide](docs/dataset.md). Use `candidates` to compare the pinned GRE glosses and examples with Merriam-Webster candidate senses. Align by meaning and part of speech and check each sense in a multi-meaning row. Preserve prior correct choices when revising a decision. Use `unmatched` with a reason where a source sense remains uncovered. Keep pronunciation variants tied to their provider dialects. Keep provider responses and licensed data in the ignored local directory. Merriam-Webster data is stored only in encrypted form. Never print, copy, or commit `config/merriam-webster.json` or the key values, and never write decrypted Merriam-Webster output to tracked files.
