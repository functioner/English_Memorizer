# Dataset construction

## Headwords and source evidence

The [GRE-CN repository](https://github.com/LER0ever/GRE-CN) provides the three pinned inputs. See the [manifest](../data/English/sources.json) for exact paths and SHA-256 digests, and the [upstream license](../data/English/GRE-CN-LICENSE.txt) for attribution.

| Source | Nonempty vocabulary rows | Distinct headwords |
| --- | ---: | ---: |
| 再要你命3000 | 3,041 | 3,034 |
| 张红岩 GRE 词以类记 | 8,096 | 7,561 |
| Magoosh Flashcards | 1,020 | 1,008 |
| Union | 12,157 | 8,216 |

The importer reads logical CSV rows, so a quoted multiline cell stays in the same record. It skips six empty GRE 3000 rows and the Zhang title/header. In Magoosh rows 935 and 941, example sentences occupy the headword column. The corresponding definition and example identify the headwords as `ingratiate` and `exonerate`. Both already occur elsewhere in the union. Source references still point to the original rows. Keys use Unicode normalization, case folding and collapsed whitespace. Original capitalizations, accents, phrase boundaries, and all row references are preserved.

`./memo seed` checks the existing union and manifest before writing evidence under `data/English/local/evidence/`. The tracked shards hold keys, spellings, row references, lists for enriched fields, and the portable comment. The private `local/curated/` and `local/pronunciations/` shards hold licensed text and audio URLs. Copy those shards to any instance authorized to use them before building its SQLite database.

## Daily dictionary batches

Merriam-Webster requires written approval for automated queries. Confirm the applicable storage and use rights for the collection workflow with the provider. Its published non-commercial quota is 1,000 queries per reference work per day, with up to two reference works. This tool uses the Collegiate Dictionary and Collegiate Thesaurus. [Merriam-Webster API terms](https://dictionaryapi.com/info/terms-of-service)

With the applicable permissions, set `MW_DICTIONARY_KEY` and `MW_THESAURUS_KEY` in the shell environment, then run batches manually.

```sh
./memo fetch collegiate --limit 200
./memo fetch thesaurus --limit 200
./memo candidates --pending 20
```

The private response cache saves each completed request. The next invocation skips cached lookups, including spelling suggestions and actual misses. The rolling 24-hour cap defaults to 1,000 attempts per Merriam-Webster work, counts failed attempts, and uses the same database across runs. Set `--daily-limit` to match your agreement and other usage. A transport error or rate limit ends the current batch. To retry an existing word or supply a documented variant, use `--word WORD --refresh` or `--word WORD --query PROVIDER_SPELLING`. Check the provider spelling and its actual senses before accepting an alternate lookup.

## Curate meanings and relationships

Inspect a word with `./memo candidates WORD`. The result shows the original GRE rows, Merriam-Webster dictionary and thesaurus sense IDs, examples, notes, labels, and any previous decision. Match each source gloss against the definitions and part of speech. A source row may need several dictionary senses, and several rows may share a sense. Include a sense only when it covers content in the supplied lists. Keep unrelated senses out of the decision. Match thesaurus senses to the accepted dictionary senses by meaning and part of speech.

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

Apply with `./memo curate decisions.json`. Each word in the file replaces the previous decision for that word. Include prior matches that still apply. For a missing meaning, leave the row pending or add the row reference to `unmatched` with a reason. If a row has several meanings and only some match, use both `rows` and `unmatched` for that reference. Use an empty thesaurus mapping after reviewing a fetched result with zero relevant matches. Omit the mapping when review is pending.

The dataset retains one object per selected meaning with its original source references. It also retains scoped synonyms, antonyms, related words, near antonyms, and phrases. `./memo links WORD` walks both outgoing and incoming links after a build. Related terms outside the GRE union remain edges without study cards.

## British and American pronunciation

Oxford Languages supplies International Phonetic Alphabet (IPA) transcriptions and links to human recordings via the Words endpoint. Its offline storage requires an Enterprise license. With the appropriate license, set `OXFORD_APP_ID` and `OXFORD_APP_KEY` and use the allowed batch and account limits. [Oxford Dictionaries API FAQ](https://developer.oxforddictionaries.com/faq)

```sh
./memo fetch en-gb --limit 100 --daily-limit 100
./memo fetch en-us --limit 100 --daily-limit 100
./memo pronunciations
./memo build
./memo audit
```

`en-gb` means British English and `en-us` means American English. Every returned IPA variant is stored with its dialect and any audio URL the provider supplies. The audit counts missing UK or US IPA and transcriptions without audio. Dictionary coverage, dialect variants and recordings depend on what the provider returns for a given word. The Oxford limit in the example is per dialect within this tool. Use smaller limits if needed for your combined Oxford account quota. A sandbox account has restricted headword coverage.

`./memo audit` also counts words with incomplete or unmatched meaning coverage and pending thesaurus review. Use it after every curation batch. A successful fetch alone establishes availability for review. Full GRE coverage requires checking the meaning of every source row.
