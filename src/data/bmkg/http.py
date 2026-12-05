"""Budgeted HTTP retrieval with an immutable per-attempt journal."""

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import math
import time
from uuid import uuid4

import requests

from .storage import digest, json_bytes, publish, read_bundle, safe_name, utc_now, utc_text


WEATHER_URL = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
RSS_URL = "https://www.bmkg.go.id/alerts/nowcast/id"
RATE = 45
TIMEOUT = (8, 25)
MAX_ATTEMPTS = 3
MAX_BACKOFF = 60


def retry_after(value, now):
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
            seconds = (dt - now).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0, seconds) if math.isfinite(seconds) else None


class Deferred(ValueError):
    """Provider asked us to wait beyond the bounded retry policy."""


class Client:
    def __init__(self, session, *, sleep=time.sleep, monotonic=time.monotonic, clock=utc_now):
        self.session = session
        self.sleep = sleep
        self.monotonic = monotonic
        self.clock = clock
        self.next_request = monotonic() + 60 / RATE

    def pace(self):
        wait = self.next_request - self.monotonic()
        if wait > 0:
            self.sleep(wait)
        self.next_request = self.monotonic() + 60 / RATE


def attempts(directory):
    result = []
    ids = set()
    for i, path in enumerate(sorted(directory.glob("attempt_*")), 1):
        if path.name != f"attempt_{i:02d}":
            raise ValueError(f"Non-contiguous attempt journal: {directory}")
        files = read_bundle(path)
        meta = json.loads(files["request.json"])
        raw = files.get(meta.get("raw_file"))
        started = datetime.fromisoformat(meta["requested_at_utc"])
        finished = datetime.fromisoformat(meta["finished_at_utc"])
        if (meta["attempt"] != i or meta["request_id"] in ids or meta["method"] != "GET"
                or started.tzinfo is None or finished.tzinfo is None or started > finished
                or meta["responded_at_utc"] != (meta["finished_at_utc"] if raw is not None else None)
                or (meta["http_status"] is not None) != (raw is not None)
                or (raw is not None and digest(raw) != meta["sha256"])
                or (result and (not result[-1][0]["transient"] or result[-1][0]["http_status"] == 200))
                or set(files) != {"request.json"} | ({meta["raw_file"]} if raw is not None else set())):
            raise ValueError(f"Invalid attempt metadata: {path}")
        ids.add(meta["request_id"])
        result.append((meta, raw))
    return result


def check_cooldown(client, root):
    """Persist server-requested cooldowns across weather and CAP invocations."""
    records = sorted((root / "cooldowns").glob("cooldown_*"))
    if records:
        until = max(datetime.fromisoformat(json.loads(read_bundle(p)["cooldown.json"])["until"])
                    for p in records)
        wait = (until - client.clock()).total_seconds()
        if wait > MAX_BACKOFF:
            raise Deferred(f"BMKG requested cooldown until {utc_text(until)}")
        if wait > 0:
            client.sleep(wait)


def fetch(client, root, journal, url, *, params=None, suffix="json"):
    """Never reissue a completed successful or terminal request within a run."""
    history = attempts(journal)
    for entry, _ in history:
        if entry["url"] != url or entry["parameters"] != params:
            raise ValueError(f"Request differs from immutable journal: {journal}")
    while True:
        if history:
            last = history[-1][0]
            if last["http_status"] == 200 or not last["transient"] or len(history) >= MAX_ATTEMPTS:
                return history
            elapsed = (client.clock() - datetime.fromisoformat(last["finished_at_utc"])).total_seconds()
            wait = max(2 ** (len(history) - 1), last["retry_after_seconds"] or 0) - elapsed
            if wait > MAX_BACKOFF:
                raise Deferred("Retry-After exceeds bounded backoff; resume later")
            if wait > 0:
                client.sleep(wait)
        # Check the persistent shared cooldown on each attempt.
        check_cooldown(client, root)
        client.pace()
        sent = client.clock()
        status = body = error = delay = None
        headers = {}
        try:
            response = client.session.get(url, params=params, timeout=TIMEOUT, allow_redirects=False)
            status, body = response.status_code, response.content
            headers = {k: response.headers[k] for k in (
                "Date", "Content-Type", "Content-Encoding", "ETag", "Last-Modified", "Retry-After"
            ) if k in response.headers}
        except requests.RequestException as exc:
            error = type(exc).__name__
            transient = isinstance(exc, (requests.Timeout, requests.ConnectionError,
                                         requests.exceptions.ChunkedEncodingError))
        finished = client.clock()
        if status is not None:
            delay = retry_after(headers.get("Retry-After"), finished)
            transient = status == 429 or 500 <= status < 600
        n = len(history) + 1
        raw_name = f"response.{safe_name(suffix)}" if body is not None else None
        record = {
            "request_id": uuid4().hex, "attempt": n, "method": "GET", "url": url,
            "parameters": params, "timeout_seconds": list(TIMEOUT), "allow_redirects": False,
            "requested_at_utc": utc_text(sent),
            "responded_at_utc": utc_text(finished) if status is not None else None,
            "finished_at_utc": utc_text(finished), "http_status": status,
            "headers": headers, "error": error, "transient": transient,
            "retry_after_seconds": delay, "raw_file": raw_name,
            "sha256": digest(body) if body is not None else None,
        }
        publish(journal, f"attempt_{n:02d}", {
            "request.json": json_bytes(record), **({raw_name: body} if raw_name else {})
        })
        history.append((record, body))
        if transient and (status == 429 or delay is not None):
            wait = max(2 ** (n - 1), delay or 0)
            try:
                until = finished + timedelta(seconds=wait)
            except OverflowError:
                until = datetime.max.replace(tzinfo=finished.tzinfo)
            publish(root / "cooldowns", "cooldown_" + record["request_id"], {
                "cooldown.json": json_bytes({"until": utc_text(until), "request_id": record["request_id"]})
            })
            if wait > MAX_BACKOFF or (status == 429 and n == MAX_ATTEMPTS):
                raise Deferred(f"BMKG throttled this run until {utc_text(until)}")
