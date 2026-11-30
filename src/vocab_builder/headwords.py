"""Reviewed headword decisions layered over the unchanged source union."""

import json
import unicodedata

from .dataset import atomic_text, key, load, shards

KINDS = ("variant", "correction", "exclude", "keep")


def decisions(data, raw, rules=None):
    if rules is None:
        rules = read_rules(data)
    if not isinstance(rules, dict):
        raise ValueError("Headword decisions must be a JSON object")
    for word, rule in rules.items():
        if word not in raw or not isinstance(rule, dict):
            raise ValueError(f"Invalid headword decision for {word!r}")
        kind, target, reason = rule.get("kind"), rule.get("target"), rule.get("reason")
        if kind not in KINDS or not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{word!r}: provide a valid kind and a reason")
        if kind in ("exclude", "keep"):
            if target is not None:
                raise ValueError(f"{word!r}: {kind} cannot have a target")
        elif (not isinstance(target, str) or not target or target != key(target)
              or target == word or len(target) > 60 or len(target.split()) > 7
              or not any(char.isalpha() for char in target)
              or any(not (char.isalpha() or char in " -'’") for char in target)
              or (target in rules and (
                  not isinstance(rules[target], dict) or rules[target].get("kind") != "keep"
              ))):
            raise ValueError(f"{word!r}: use a normalized canonical target with no decision of its own")
    return rules


def read_rules(data):
    path = data / "headwords.json"
    return load(path) if path.exists() else {}


def comment_overrides(data):
    path = data / "headword-comments.json"
    comments = load(path) if path.exists() else {}
    if not isinstance(comments, dict) or any(not isinstance(text, str) for text in comments.values()):
        raise ValueError(f"{path} must map headwords to comment strings")
    return comments


def catalog(data, raw=None, rules=None):
    raw = shards(data / "words") if raw is None else raw
    if not raw:
        raise ValueError("No word shards. Run seed first.")
    rules = decisions(data, raw, rules)
    overrides = comment_overrides(data)
    active = {}
    for word, record in raw.items():
        if word not in rules or rules[word]["kind"] == "keep":
            active[word] = {**record, "sources": {s: list(refs) for s, refs in record["sources"].items()}}
    for word, rule in rules.items():
        if rule["kind"] in ("exclude", "keep"):
            continue
        target = rule["target"]
        source = raw[word]
        entry = active.setdefault(target, {
            "spellings": [target], "sources": {}, "meanings": [], "pronunciations": [],
            "relations": [], "comments": overrides.get(target, ""),
        })
        entry.setdefault("headword_forms", {})[word] = {
            **rule, "spellings": source["spellings"], "sources": source["sources"],
        }
        for name, refs in source["sources"].items():
            entry["sources"][name] = sorted(set(entry["sources"].get(name, ())) | set(refs))
        if rule["kind"] == "variant":
            entry["spellings"] = list(dict.fromkeys([*entry["spellings"], *source["spellings"]]))
    return dict(sorted(active.items())), rules


def write_decision(data, word, kind, target, reason):
    raw = shards(data / "words")
    rules = decisions(data, raw)
    word = key(word)
    if kind == "reset":
        if word not in raw or target is not None:
            raise ValueError("Use reset with an original GRE headword and no target")
        rules.pop(word, None)
    else:
        rule = {"kind": kind, "reason": reason}
        if target is not None:
            rule["target"] = key(target)
        rules[word] = rule
    active, _ = catalog(data, raw, rules)
    atomic_text(data / "headwords.json", json.dumps(rules, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return {"word": word, "decision": rules.get(word), "study_headwords": len(active)}


def simple(word):
    return "".join(c for c in unicodedata.normalize("NFKD", word) if c.isalnum())


SUFFIX_PAIRS = (("our", "or"), ("ise", "ize"), ("isation", "ization"),
                ("ence", "ense"), ("re", "er"), ("logue", "log"))
VARIANT_PAIRS = (("draught", "draft"), ("grey", "gray"), ("mould", "mold"),
                 ("artefact", "artifact"), ("manoeuvre", "maneuver"))


def same_style(word, all_words):
    for left, right in SUFFIX_PAIRS:
        for old, new in ((left, right), (right, left)):
            if word.endswith(old) and (candidate := word[:-len(old)] + new) in all_words:
                yield candidate
    for a, b in VARIANT_PAIRS:
        if word == a and b in all_words:
            yield b
        if word == b and a in all_words:
            yield a


def one_edit(left, right):
    if len(left) > len(right):
        left, right = right, left
    if len(right) - len(left) > 1:
        return False
    if len(left) == len(right):
        differing = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
        return len(differing) == 1 or (
            len(differing) == 2 and differing[1] == differing[0] + 1
            and left[differing[0]] == right[differing[1]]
            and left[differing[1]] == right[differing[0]]
        )
    i = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), len(left))
    return left[i:] == right[i + 1:]


def scan(data, word=None, include_reviewed=False):
    raw = shards(data / "words")
    active, rules = catalog(data, raw)
    evidence = shards(data / "local" / "evidence")
    groups = {}
    for term in raw:
        groups.setdefault(simple(term), set()).add(term)
    if word is not None:
        word = key(word)
        if word not in raw and word not in active:
            raise ValueError(f"Unknown headword {word!r}")
        terms = [word]
    else:
        terms = sorted(raw if include_reviewed else raw.keys() - rules.keys())

    def details(term):
        return {"word": term, "decision": rules.get(term),
                "sources": raw.get(term, {}).get("sources", {}), "evidence": evidence.get(term, {})}

    flags = []
    for term in terms:
        alternatives = (groups.get(simple(term), set()) | set(same_style(term, raw))) - {term}
        suggestions = {other: "spelling pattern" for other in alternatives}
        if word is not None:
            for other in raw.keys() - {term}:
                if one_edit(term, other):
                    suggestions.setdefault(other, "one edit apart")
        ordered = sorted(suggestions, key=lambda other: (
            suggestions[other] != "spelling pattern", -len(raw[other]["sources"]), other))
        if word is not None or any(other not in rules for other in ordered) or (include_reviewed and term in rules):
            flags.append({**details(term), "suggestions": [
                {**details(other), "reason": suggestions[other]} for other in ordered
            ]})
    return {"source_headwords": len(raw), "study_headwords": len(active),
            "decisions": len(rules), "review": flags}
