"""One-way migration from the EMMW1 format to readable local storage."""

import hashlib
import hmac
import json
import zlib

from . import merriam_webster as mw
from .dataset import dump, load, merge_shards, unique_object

MAGIC = b"EMMW1"
HEADER_SIZE = len(MAGIC) + 8 + 16
TAG_SIZE = 32


def derive_keys(keys):
    # EMMW1 used the dictionary and thesaurus keys in this order.
    encoded = json.dumps([keys["collegiate"], keys["thesaurus"]]).encode()
    # Fixed key-derivation label of the old encrypted format. Changing it makes legacy files unreadable.
    prk = hmac.digest(b"english-memorizer/merriam-webster/v1", encoded, "sha256")
    encryption = hmac.digest(prk, b"encrypt\x01", "sha256")
    authentication = hmac.digest(prk, b"authenticate\x01", "sha256")
    key_id = hmac.digest(prk, b"key id\x01", "sha256")[:8]
    return encryption, authentication, key_id


def read_record(keys, blob, context):
    if not blob.startswith(MAGIC) or len(blob) < HEADER_SIZE + TAG_SIZE:
        raise ValueError("Invalid legacy Merriam-Webster record")
    encryption, authentication, key_id = keys
    header, ciphertext, tag = blob[:HEADER_SIZE], blob[HEADER_SIZE:-TAG_SIZE], blob[-TAG_SIZE:]
    if header[len(MAGIC):len(MAGIC) + 8] != key_id:
        raise ValueError("Legacy data needs its original dictionary and thesaurus keys. "
                         "Use mw-migrate --from-keys FILE.")
    expected = hmac.new(authentication, header + len(context).to_bytes(4, "big") + context + ciphertext,
                        hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Legacy Merriam-Webster record failed its integrity check")
    nonce = header[-16:]
    blocks = range((len(ciphertext) + 31) // 32)
    stream = b"".join(hmac.digest(encryption, nonce + i.to_bytes(8, "big"), "sha256")
                      for i in blocks)[:len(ciphertext)]
    packed = (int.from_bytes(ciphertext, "big") ^ int.from_bytes(stream, "big")).to_bytes(
        len(ciphertext), "big")
    try:
        return json.loads(zlib.decompress(packed), object_pairs_hook=unique_object)
    except zlib.error as exc:
        raise ValueError("Invalid compressed legacy Merriam-Webster record") from exc


def migrate(db, data, key_file=None):
    encrypted, plaintext = mw.legacy_paths(data)
    archive = data / "local" / "merriam-webster-legacy"
    moves = {}
    for source in (*encrypted, *plaintext):
        destination = archive / source.name
        if destination.exists() and destination.read_bytes() != source.read_bytes():
            raise ValueError(f"Migration backup already exists with different contents: {destination}")
        moves[source] = destination

    with db:
        db.execute("BEGIN IMMEDIATE")
        responses = db.execute("""
            SELECT provider, word, body FROM response
            WHERE provider IN ('collegiate', 'thesaurus') AND typeof(body) = 'blob'
        """).fetchall()
        keys = derive_keys(mw.api_keys(mw.CREDENTIALS, key_file)) if encrypted or responses else None
        groups = {}
        for source in (*encrypted, *plaintext):
            letter = source.stem
            records = (read_record(keys, source.read_bytes(), f"curated/{letter}".encode())
                       if source.suffix == ".enc" else load(source))
            merge_shards([(source, records)])
            target = mw.directory(data) / f"{letter}.json"
            if target not in groups:
                groups[target] = load(target) if target.exists() else {}
            group = groups[target]
            for word, record in records.items():
                if word in group and group[word] != record:
                    raise ValueError(f"Conflicting local Merriam-Webster records for {word!r}")
                group[word] = record

        for row in responses:
            provider, word = row["provider"], row["word"]
            body = read_record(keys, row["body"], f"response/{provider}/{word}".encode())
            db.execute("UPDATE response SET body = ? WHERE provider = ? AND word = ?",
                       (dump(body), provider, word))
        for path, records in groups.items():
            mw.write_curated(path, records)

    if moves:
        archive.mkdir(parents=True, exist_ok=True)
        for source, destination in moves.items():
            source.replace(destination)
    return {"responses": len(responses), "shards": len(groups), "archived": len(moves)}
