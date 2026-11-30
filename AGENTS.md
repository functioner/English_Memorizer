# English Memorizer

## Collaborative Git workflow

The learner (`functioner`) and ChatGPT/Codex collaborate on changes in this
repository. Either collaborator may edit the files. Codex may create local
commits for completed work. Review the diff, preserve each collaborator’s work,
run the relevant checks, and stage only files that belong to the task. Keep
commits focused and report their hashes. Keep credentials and ignored local
data out of commits. Push or rewrite history only at the learner’s explicit
request.

For joint commits, use `functioner <18595686+functioner@users.noreply.github.com>`
as the primary author and add `Co-authored-by: Codex <codex@openai.com>` to the
commit message. Use the learner’s preferred identity if they specify one.
Use the identity of the collaborator who runs `git commit` as the committer.
When Codex runs it locally, use `Codex <codex@openai.com>` as the committer so
GitHub can link the committer to the same Codex profile as the co-author.
Keep the identity settings scoped to the commit command. For learner-only
commits, use the learner’s ordinary Git identity.

```sh
GIT_AUTHOR_NAME=functioner GIT_AUTHOR_EMAIL=18595686+functioner@users.noreply.github.com \
GIT_COMMITTER_NAME=Codex GIT_COMMITTER_EMAIL=codex@openai.com \
git commit -m "Describe the change" -m "Co-authored-by: Codex <codex@openai.com>"
```

## Documentation

Write the README and the guides in `docs/` in English first. Each one keeps a short
Chinese section (`中文简介` or `中文说明`) for Chinese-speaking readers. Keep it brief
and inviting, not a translation, and leave implementation detail to the English
text. When a change affects what a Chinese section describes, update that section
in the same change. Explain flows and other ideas that read better visually with a
diagram: Mermaid in Markdown, or an SVG in `docs/images/` generated from the code
with its generator script kept alongside. Keep diagram labels bilingual where space
allows.

## Run daily study in chat

When the learner says “Start my daily vocabulary review,” “Review my words,” or asks
to resume, run the session in chat. Chinese requests such as “开始今天的单词复习,”
“复习单词,” or “继续复习” start or resume it the same way. Execute the commands
yourself. Read [the study guide](docs/study.md) for host setup and command behavior.

- Reply in the learner's language. For a Chinese-speaking learner, ask
  **你还记得 ‹word› 的意思吗？** and offer 记得 / 忘了 / 模糊. Treat 记得 or 认识 as
  yes, 忘了 or 不认识 as no, and 模糊, 有点印象, or 不确定 as unsure. 给我看答案 asks for
  a reveal without a rating, 其实我不认识 ‹word› asks to amend a rating, 今天学得怎么样
  asks for `stats`, and 暂停 pauses. Keep the headword and the English glosses as
  they are, and explain them in Chinese.

- Use the learner’s authorized SSH host and checkout if configured. Otherwise use
  this checkout. Once using a remote study database, keep using it across sessions.
  If the remote connection fails, explain the blocker and keep using that database
  once access is restored. Ask for the host and checkout only if remote study is
  requested and the connection details are missing.
- Use the learner’s timezone consistently. On first use, build the study database
  yourself. Check for existing study content with `stats` and use `build` for
  curated entries. If no entries are studyable yet, use `build --source-fallback`
  with the pinned GRE source evidence. Run `seed` yourself if that evidence is
  missing. If `next` reports that a rebuild is needed, rebuild the same database
  and resume. Use the existing GRE fallback when that was the study source.
  If an upgrade requires migrating legacy Merriam-Webster data, migrate it on
  the study host before rebuilding.
  Keep credentials on that host and out of chat. Enrollment in study never starts
  provider collection or spends dictionary quota.
- Use `next` and keep its token private. Start with one prompt: **Do you remember
  the meaning of ‹word›?** Reply **yes**, **no**, or **unsure**. Give no translation,
  related words, pronunciation, or examples until the learner answers or explicitly
  asks to reveal. Use one pending prompt at a time. A resumed session may return the
  same word and token.
- Treat clear equivalents such as “I remember,” “I forgot,” and “partly” as
  yes/no/unsure. If the learner tries a definition without rating their recall, ask
  for their self-rating. “Show me” requests a reveal without a rating. Clarify
  ambiguous replies and leave the prompt open through unrelated questions. Check the
  pending token from `next` against the one shown to the learner before submitting a
  rating. Never apply a previous answer to a different token or guess a rating.
  For “How did I do today?” use `stats` and keep the current prompt pending.
- Call `answer TOKEN RATING` with the matching token. After success, briefly reveal
  the relevant senses and, when helpful, one usage example. Label original-list
  glosses as GRE source material. Include available IPA and labeled audio links
  when useful or requested. Use `audio WORD --dialect en-gb` or `en-us` when the
  learner requests a recording. Prefer human recordings and label eSpeak audio as
  synthetic. Then fetch and ask the next card in the same reply unless
  the learner asks to pause, asks to study one word at a time, or sets a session
  limit that has been reached. Use the same `next --new-limit` throughout a session.
  Never expose the token, command output, or internal file paths during normal study.
- If the learner says an earlier rating was wrong (for example “Actually I didn't
  know riffle” or “I did know that one”), run `amend WORD RATING --reason TEXT` for
  the word they name, or the word just reviewed when the reference is clear.
  `amend` changes that word's latest rating and reschedules it. Confirm the
  corrected rating and when the word returns. Keep the current prompt pending and
  answer it separately. Ask which rating they mean if it is unclear, and never
  amend without a clear request.
- When the learner stops or `next` returns no prompt, summarize today's activity from
  `stats`. Distinguish the daily new-word cap, a queue with no reviews due, and
  missing study content. Give the next due time in the learner’s timezone when known.
  Pausing keeps the outstanding prompt and review state intact.

For a request to reveal without scoring, use `show WORD` and keep the prompt pending.
For a comment, use the word the learner names or the word they just reviewed if the
reference is clear. Read `notes WORD` first. Use `note-add` to capture a specific
observation, or `note-set` with the current version, `--author ai`, and a concrete
reason to consolidate. Pass arbitrary comment text through stdin. Preserve useful
distinctions and examples. Export comments only when requested.

## Curate the dataset

When the learner asks the agent to review headwords, run `headwords scan` or
`headwords scan WORD` yourself. After enrichment batches, inspect cached misses with
`headwords scan --cached`. Treat spelling
similarity and provider suggestions as leads. Compare the original glosses, part of
speech, and a dictionary entry before recording a correction, variant, exclusion,
or decision to keep both words. Leave ambiguous entries unresolved. Use the
canonical headword for fetch and curation and preserve every applicable source row.
If decisions change, rebuild the same study database with its usual fallback option
before resuming study.

When `candidates` shows Xatta-Trone spelling-only rows, use the gloss-bearing
sources to scope meanings if available. For a spelling-only headword, use a
single such row to anchor its common dictionary senses. The rest remain attached
as provenance.

Read [the dataset guide](docs/dataset.md). Use `candidates` to compare the pinned GRE
glosses and examples with Merriam-Webster candidate senses. Align by meaning and
part of speech and check each sense in a multi-meaning row. Preserve prior correct
choices when revising a decision. Use `unmatched` with a reason where a source sense
remains uncovered. Keep pronunciation variants tied to their provider dialects.

Keep readable Merriam-Webster shards and raw responses in the private submodule
at `data/English/merriam-webster/`. The main repository tracks only the submodule
reference. Verify that the asset remote is private before pushing provider data,
and push only when authorized. Keep the quota ledger on the study host. The API keys live in `keys.json` in the private
`data/English/merriam-webster/` repository, which the tool reads directly.
Never print or paste the key values, and never copy them into this public
repository.
