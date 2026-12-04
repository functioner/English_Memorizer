"""Typo audit: list suspect headwords and verify a proposed spelling against Merriam-Webster.

The chat agent supplies the judgment. `suspects` gathers the evidence it needs, and
`verify` proves that a proposed spelling has Merriam-Webster senses before a
correction is recorded.
"""

from . import headwords, merriam_webster, providers
from .dataset import key, shards

KINDS = ("correction", "variant")


def suspects(db, data, limit=None, word=None):
    """Words whose cached Collegiate lookup gave no senses, with evidence for review."""
    raw = shards(data / "words")
    rules = headwords.read_rules(data)
    evidence = shards(data / "local" / "evidence")
    result = []
    for miss in providers.cached_misses(db, rules, word, False):
        term = miss["word"]
        if term not in raw:
            continue
        _, body = providers.response_for(db, "collegiate", term)
        returned = [entry["meta"]["id"] for entry in body or [] if isinstance(entry, dict)]
        result.append({
            "word": term,
            "glosses": [item["gloss"] for item in evidence.get(term, {}).values() if item.get("gloss")],
            "dictionary_suggestions": miss["suggestions"][:8],
            "dictionary_entries": returned[:8],
            "list_neighbors": sorted(other for other in raw if other != term
                                     and headwords.one_edit(term, other))[:8],
        })
        if limit is not None and len(result) >= limit:
            break
    return {"suspects": result, "count": len(result)}


def verify(db, data, word, target, fetch=False, delay=0.0):
    """Check that TARGET has Collegiate senses, fetching it once if asked."""
    raw = shards(data / "words")
    word, target = key(word), key(target)
    if word not in raw:
        raise ValueError(f"Unknown headword {word!r}")
    if target == word:
        raise ValueError("The proposed spelling matches the headword")
    lookup, body = providers.response_for(db, "collegiate", target)
    fetched = False
    if body is None and fetch:
        merriam_webster.require_checkout(data)
        report = providers.fetch(db, "collegiate", [target], 1, 1000, delay=delay, data=data)
        if report.get("quota_reached"):
            raise ValueError("The Merriam-Webster daily quota is used up. Verify again later.")
        lookup, body = providers.response_for(db, "collegiate", target)
        providers.backup_mw(db, data)
        fetched = True
    _, original = providers.response_for(db, "collegiate", word)
    suggested = any(isinstance(item, str) and key(item) == target for item in original or [])
    senses = providers.mw_candidates(body, lookup) if body is not None else {}
    if not senses and original:
        # The headword's own lookup often returns the target entry, e.g. counterclaim for counter-claim.
        senses = providers.mw_candidates(original, target)
    return {
        "word": word,
        "target": target,
        "cached": body is not None or bool(senses),
        "fetched": fetched,
        "suggested_by_dictionary": suggested,
        "senses": [{"id": ident, "part": sense.get("part_of_speech"), "definition": sense.get("definition")}
                   for ident, sense in senses.items()][:12],
        "verified": bool(senses),
        "glosses": [item["gloss"] for item in shards(data / "local" / "evidence").get(word, {}).values()
                    if item.get("gloss")],
    }


def apply(db, data, word, target, kind, reason, fetch=False, delay=0.0):
    """Record a correction or variant only after Merriam-Webster verifies the target."""
    if kind not in KINDS:
        raise ValueError(f"Use one of: {', '.join(KINDS)}")
    if not reason or not reason.strip():
        raise ValueError("Give a reason that compares the GRE gloss with the dictionary sense")
    result = verify(db, data, word, target, fetch, delay)
    if not result["verified"]:
        raise ValueError(f"Merriam-Webster has no senses for {result['target']!r}"
                         + ("" if result["cached"] else ". Add --fetch to look it up"))
    reason = reason.strip()
    link = "https://www.merriam-webster.com/dictionary/" + result["target"].replace(" ", "%20")
    if link not in reason:
        reason = f"{reason} Verified: {link}"
    result["decision"] = headwords.write_decision(data, result["word"], kind, result["target"], reason)
    return result
