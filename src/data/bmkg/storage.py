"""Immutable, hash-checked bundles and the shared collector lock."""

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import tempfile
from time import sleep
from uuid import uuid4


RAW = Path("data/CAIST_BMKG_API")
PROCESSED = Path("data/processed/bmkg")
BOUNDARY = Path("data/processed/spatial/batas_kecamatan_bandung_raya.geojson")
ATTRIBUTION = "BMKG (Badan Meteorologi, Klimatologi, dan Geofisika)"


def utc_now():
    return datetime.now(timezone.utc)


def utc_text(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(body):
    return sha256(body).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(",", ":")) + "\n").encode()


def csv_bytes(rows, fields):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def read_csv(body):
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("Missing or duplicate CSV headers")
    rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("Malformed CSV row")
    return rows


def run_id(prefix):
    return f"{prefix}_{utc_now():%Y%m%dT%H%M%S%fZ}_{uuid4().hex[:10]}"


def safe_name(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", value):
        raise ValueError(f"Unsafe archive name: {value!r}")
    return value


def relative_path(name):
    return Path(*(safe_name(part) for part in name.split("/")))


def publish(parent, name, files):
    """Write on the same volume and expose only complete bundles."""
    target = parent / safe_name(name)
    if "file_hashes.json" in files:
        raise ValueError("Reserved bundle filename")
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=parent) as workspace:
        stage = Path(workspace) / "bundle"
        stage.mkdir()
        contents = {**files, "file_hashes.json": json_bytes({
            key: digest(body) for key, body in files.items()
        })}
        for key, body in contents.items():
            path = stage / relative_path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
        # Valid bundles are nonempty; rename cannot replace one on POSIX either.
        for attempt in range(4):
            if target.exists() or target.is_symlink():
                raise FileExistsError(target)
            try:
                os.rename(stage, target)
                break
            except OSError as exc:
                # Sync and antivirus tools on Windows can briefly hold a directory open.
                if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 3:
                    raise
                sleep(0.15 * 2 ** attempt)
    return target


def read_bundle(path):
    entries = list(path.rglob("*"))
    if path.is_symlink() or any(p.is_symlink() for p in entries):
        raise ValueError(f"Symlink in bundle {path}")
    manifest = json.loads((path / "file_hashes.json").read_bytes())
    files = {p.relative_to(path).as_posix() for p in entries if p.is_file()}
    if files != set(manifest) | {"file_hashes.json"} or "file_hashes.json" in manifest:
        raise ValueError(f"File inventory mismatch: {path}")
    result = {}
    for name, expected in manifest.items():
        body = (path / relative_path(name)).read_bytes()
        if digest(body) != expected:
            raise ValueError(f"SHA-256 mismatch: {path / name}")
        result[name] = body
    return result


@contextmanager
def collector_lock(parent, *, source="BMKG"):
    """OS releases the exclusive lock if the collector is interrupted."""
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / ".collector.lock").open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            lock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            lock = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            lock()
        except OSError as exc:
            raise ValueError(f"Another {source} collector holds the shared request budget") from exc
        try:
            yield
        finally:
            unlock()
