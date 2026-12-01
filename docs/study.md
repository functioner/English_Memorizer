# Daily vocabulary review with Codex or Claude Code

> **中文说明**：用 Codex 或 Claude Code 打开本仓库，说“开始今天的单词复习”即可开始，
> AI 会全程用中文和你对话。它每次只问一个词，你回答记得、忘了或模糊，它再揭晓释义和
> 发音，并安排下次复习。说“暂停”暂停，“给我看答案”直接看答案，“其实我不认识 ‹单词›”
> 更正评分，“今天学得怎么样”查看进度。在 Claude Code 里（包括手机），记得 / 忘了 / 模糊
> 会以选项弹出，点一下即可作答。学习记录只保存在学习主机的 SQLite
> 数据库里，也可以通过 Claude Code Remote Control 在手机上学。下文是英文详细说明。

Open this repository in Codex or Claude Code. Both agents follow
[the repository instructions](../AGENTS.md), so they run study the same way. In a
chat for the project, say:

> Start my daily vocabulary review. Ask one word at a time, wait for my
> self-rating, and keep my progress between sessions.

The agent runs `./vocab` and shows one word without an answer. Reply **yes**,
**no**, or **unsure**. After each rating, the agent reveals the study entry and asks
the next word. Say **“Pause”** to stop, **“Show me”** to reveal without scoring, or
**“Review only due words today”** to skip new words. Say **“Actually I didn't know ‹word›”** (or that you did) to
correct an earlier rating. You can ask to add or consolidate comments in the same chat.
Chinese works too: say **“开始今天的单词复习”** and reply 记得, 忘了, or 模糊, and the
agent runs the session in Chinese. `./vocab study` also accepts 记得, 忘了, 模糊, and
更正 ‹rating›.
The database retains your reviews and any unanswered prompt.

Where the agent's client can show multiple-choice questions, such as Claude Code's
question dialog, each word arrives with **yes**, **no**, and **unsure** as buttons,
so you tap a rating instead of typing it. The dialog also has a free-text field for
“Show me,” “Pause,” a correction, or a comment. The reveal for the previous word
appears at the top of the next question. Clients without such a dialog ask in plain
text.

If no study database is ready, the agent builds it from the curated dataset or the
original GRE glosses. The GRE fallback uses the pinned source files and works without
dictionary API credentials. Cards from spelling-only lists need a curated meaning
before they enter the review queue. Enrichment is a separate action.

## Use the same database from a remote host

Use a persistent checkout on your Ubuntu server and authorized SSH access from your
agent's environment. In the study chat, give the agent your actual alias and checkout path:

> Use my vocabulary database over SSH on `my-vocab-server` at
> `/home/me/agentic_vocabulary_builder`. Use America/Los_Angeles for daily counts.
> Start my daily vocabulary review.

Keep using that checkout from any laptop, phone, or agent session. The default
database is `state/vocab.sqlite3` within the checkout. For a custom location use
the same `VOCAB_DB` and `VOCAB_TZ` across sessions. `--db` and `--data` can also be
placed before the subcommand. The private submodule carries a backup of the
provider keys.

If you upgrade from `./memo`, rename any exported `MEMO_DB`, `MEMO_DATA`,
`MEMO_TZ`, and `MEMO_MW_KEYS` settings to their `VOCAB_*` counterparts.
Initialize the private Merriam-Webster submodule on the study host if you use
curated entries. Keep `data/English/local/` on that host or transfer it privately.
[Private asset setup](dataset.md#private-merriam-webster-storage)

The agent uses the JSON commands `next`, `answer`, and `stats` for the chat interaction.
For direct terminal access, the optional SSH command is:

```sh
ssh -t my-vocab-server 'cd ~/agentic_vocabulary_builder && VOCAB_TZ=America/Los_Angeles ./vocab study'
```

## Study from your phone with Claude Code Remote Control

Claude Code's Remote Control lets you drive a Claude Code session on the study
host from the Claude mobile app or claude.ai. Commands keep running on the host, with its
study database, quota ledger, and private submodule. A cloud session started
from GitHub has none of these, so use it only for code or doc changes.

Remote Control attaches to a running Claude Code process. Exiting Claude Code
ends the remote session, and so does closing a plain SSH login. Run Claude Code
inside `tmux` so it outlives the SSH connection:

```sh
ssh my-vocab-server
tmux new -s vocab           # later: tmux attach -t vocab
cd ~/agentic_vocabulary_builder
claude
```

In Claude Code, run `/remote-control` (or `/rc`) and open the link or QR code
on your phone. Detach from tmux with `Ctrl-b` then `d`, then log out of SSH. From the phone, say
**“Start my daily vocabulary review”** or ask for an enrichment batch as usual.

- The host must stay on and online. After a reboot or a closed session, repeat
  the steps above.
- Each word's yes / no / unsure choices appear as buttons you can tap.
- Permission prompts appear on the phone. For long enrichment batches,
  configure allow rules first so a prompt doesn't stall the batch.
- Remote Control requires a paid Claude plan and a recent Claude Code
  (`claude update`). Install tmux with `sudo apt install tmux` or
  `brew install tmux`.

## Move to a new study host

If you're switching laptops and keeping the same SSH study host, keep using
that host and checkout. Follow this checklist when the database itself moves.

- [ ] Pause study and let any enrichment or build commands finish on the old
  host. Record the output of `./vocab stats` with your usual timezone and paths.
- [ ] Clone the repository on the new host and check out the same revision.
  Bring over any uncommitted vocabulary edits you want to keep.
- [ ] If you study curated Merriam-Webster entries, initialize the private submodule
  at the same revision using authorized GitHub SSH access. Bring over any local
  dictionary edits that have yet to be pushed to the private asset repository.
- [ ] Privately copy these Git-ignored files from the old host while the tool
  is idle. If you use `VOCAB_DATA` or `--data`, copy the data directories from
  your custom data root.
  - `state/vocab.sqlite3`, or the database you selected with `VOCAB_DB` or
    `--db`. It contains review history, due dates, the unanswered prompt, and
    comment revisions. You can also transfer a snapshot made with SQLite's
    backup API.
  - `data/English/local/` for GRE glosses and examples, pronunciations, and the
    provider cache and request history.
- [ ] Set the new host's database and data paths if customized, and keep your
  usual `VOCAB_TZ` (for example, `America/Los_Angeles`). Run `./vocab stats` on the
  new host and compare your studyable word count and progress with the old host.
- [ ] If the tool asks for a rebuild, target the restored database. Use
  `./vocab build --source-fallback` if you study with the original GRE glosses,
  or `./vocab build` if you study curated entries only.
- [ ] Tell the agent the new SSH alias and checkout path, or run `./vocab study` on
  the new host. Confirm you can resume before retiring the old copy.

You can study and rebuild with the copied data without provider credentials.
To fetch new data there, initialize the private submodule: its `keys.json`
supplies the provider keys.

## Review behavior

![The study loop: ask one word, rate yes, unsure, or no, reveal the meaning, reschedule with FSRS, and repeat from the due queue; a mistaken rating can be amended](images/study-loop.svg)

The study workflow follows the three-way recall and due-review model exposed by [MaiMemo’s memo-api skill](https://github.com/maimemo/memo-skills/tree/main/memo-api). For local scheduling it uses the [FSRS-6 memory model](https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm#fsrs-6), which originated in MaiMemo’s DHP research. The published default weights update difficulty and stability. The application targets 90% recall for `yes` and uses shorter retry steps for `no` and `unsure`.

| Answer | Meaning | Next prompt |
| --- | --- | --- |
| `yes` | Recalled the relevant meaning | At the FSRS interval, rounded to at least one day |
| `no` | Forgot the meaning | In 10 minutes |
| `unsure` | Recall was partial or fuzzy | Within 24 hours |

To correct a rating after the reveal, run `./vocab amend WORD RATING` or ask in chat.
It changes the word's latest rating and replays the word's reviews through FSRS, so
stability, difficulty, and the next due time match what that rating would have
produced at the time. A correction from `yes` to `no` usually makes the word due
right away. The `review_amendment` table records each correction with the previous
rating, time, and reason. In `./vocab study`, type `amend no` (or `yes`, `unsure`)
at the next prompt to correct the card you just answered.

Due reviews come first, oldest first. Within the daily new-word limit, each new
prompt draws randomly from all studyable words you haven't reviewed yet. After
you rebuild the same database, newly added studyable words join that pool and
your review history carries over. One outstanding prompt is shared across
terminal and chat sessions. Repeating an answer with the same token and rating
returns the reveal without recording a second review. This is a local schedule
with its own history.

## Comments and audit trail

### Feedback loop

Study feedback takes one of two paths.

| Feedback | Example | Where it goes | Effect |
| --- | --- | --- | --- |
| Personal memory aid | “I confuse *riffle* with *rifle*.” | A comment in the study database | Shown at later reveals. Scheduling is unchanged. |
| Dataset problem | “The meaning of *riffle* looks incomplete.” | A curation or headword decision | Fixes the card for every checkout after a rebuild. |

1. **Comment.** During study, say what you want to remember. The agent reads the
   word's comment and its history, then appends or consolidates it with `note-add`
   or `note-set`. Every revision keeps its author, reason, time, and text.
2. **Review.** The comment appears with the word's answer in chat and as
   “Your comment” in `./vocab study`. Merged spellings carry their comments onto
   the shared card.
3. **Export (optional).** `./vocab export-notes` writes changed comments into the
   `comments` field of `data/English/words/<letter>.json`. Corrected spellings
   outside the original lists go to `data/English/headword-comments.json`. After a
   commit and pull, other checkouts load them on rebuild. When the database and the
   JSON both changed a comment, export and rebuild stop with a conflict.
4. **Dataset fixes.** A wrong or incomplete reveal is recorded as a curation
   decision or headword decision, not as a comment. Ask during study, and the agent
   reviews it in the next curation pass. The fix reaches study after a rebuild.
   [Curate meanings](dataset.md#curate-meanings-and-relationships) ·
   [Review spellings](dataset.md#review-spellings-before-or-during-enrichment)

> [!WARNING]
> `data/English/words/` is tracked in the public repository. Exported comments
> become public when pushed. Keep personal comments in the local database and back
> it up, or export only comments you are willing to publish.

Planned and not yet implemented: export comments to the private
`data/English/merriam-webster/` submodule instead, so they are versioned without
being published.

```sh
./vocab notes abandon
./vocab note-add abandon --reason 'Study observation' --text 'I confuse the verb and noun.'
./vocab note-set abandon --if-version 1 --author ai --reason 'Merged duplicate notes' --stdin
./vocab export-notes
```

Use the current version from `notes` when replacing a comment. For multiline edits, pipe the revised text into `note-set ... --stdin`. Each revision records its author, reason, timestamp and full text. The agent can inspect earlier versions before editing. Export writes the current comment into its JSON shard, where `git diff -- data/English/words` shows the change. When both the database and the dataset independently change the same comment, export and rebuild report a conflict. Inspect the two versions and put the reconciled text in SQLite and in the shard before retrying.
