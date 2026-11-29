"""Read the linked public Anki deck without importing it into an Anki profile."""

import io
import re
import sqlite3
import struct
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from zipfile import BadZipFile, ZipFile

SHARED_ID = 224528218
ORIGIN = "https://ankiweb.net"
DECK_URL = f"{ORIGIN}/shared/info/{SHARED_ID}"
DECK_FILENAME = "barrons.apkg"
COLLECTION = "collection.anki2"


def protobuf_field(data, wanted):
    """Read one length-delimited field from AnkiWeb's public item metadata."""
    def read_int(offset):
        value = 0
        for shift in range(0, 70, 7):
            if offset >= len(data):
                break
            byte = data[offset]
            offset += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value, offset
        raise ValueError("Invalid AnkiWeb item metadata")

    offset = 0
    while offset < len(data):
        tag, offset = read_int(offset)
        wire_type = tag & 7
        if wire_type == 0:
            _, offset = read_int(offset)
        elif wire_type in (1, 5):
            offset += 8 if wire_type == 1 else 4
        elif wire_type == 2:
            size, offset = read_int(offset)
            end = offset + size
            if end > len(data):
                break
            if tag >> 3 == wanted:
                return data[offset:end]
            offset = end
        else:
            break
    raise ValueError("AnkiWeb did not return a public deck download link")


def download_deck(fetch):
    query = urlencode({"sharedId": SHARED_ID, "cb": int(time.time())})
    metadata = fetch(f"{ORIGIN}/svc/shared/item-info?{query}")
    available = protobuf_field(metadata, 1)
    deck = protobuf_field(available, 10)
    key = protobuf_field(deck, 5).decode("utf-8")
    url = f"{ORIGIN}/svc/shared/download-deck/{SHARED_ID}?{urlencode({'t': key})}"
    return fetch(url)


def collection_bytes(package):
    try:
        with ZipFile(io.BytesIO(package)) as archive:
            files = archive.namelist()
            if files.count(COLLECTION) != 1:
                raise ValueError("Expected the legacy collection.anki2 in the linked Barron's deck")
            if archive.getinfo(COLLECTION).file_size > 16 * 1024 * 1024:
                raise ValueError("Barron's collection exceeds the expected size")
            collection = archive.read(COLLECTION)
    except (BadZipFile, struct.error) as exc:
        raise ValueError("Expected the Barron's .apkg ZIP package") from exc
    if not collection.startswith(b"SQLite format 3\0"):
        raise ValueError("Barron's collection is not a SQLite database")
    return collection


def rows(collection):
    # A temporary file works with Python 3.9, which lacks Connection.deserialize.
    with TemporaryDirectory() as directory:
        path = Path(directory) / COLLECTION
        path.write_bytes(collection)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for ident, fields in db.execute("SELECT id, flds FROM notes ORDER BY id"):
                parts = fields.split("\x1f")
                if len(parts) != 2 or not all(part.strip() for part in parts):
                    raise ValueError(f"Barron's note {ident}: expected a headword and gloss")
                front, back = parts
                spelling, count = re.subn(r" \((adj|prep|n|v)\)$", "", front.strip())
                details = {"gloss": back.strip()}
                if count:
                    details["original_headword"] = front
                yield ident, spelling, details
