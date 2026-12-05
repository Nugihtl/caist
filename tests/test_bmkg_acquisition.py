"""Tests use synthetic fixtures or the preserved offline pilot; no live HTTP."""

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from shapely.geometry import box

from scripts.extract_bmkg_kemendagri import extract
from src.data.bmkg import admin, cli, http, nowcast, storage, weather


ROOT = Path(__file__).resolve().parents[1]
PILOTS = ROOT / "data/CAIST_API_PILOT"
ADM4 = "32.73.01.1001"


@pytest.fixture
def stage():
    return nowcast.districts((ROOT / storage.BOUNDARY).read_bytes())


@pytest.fixture
def evidence(stage):
    current, counts = [], []
    for code, (p, _) in sorted(stage.items()):
        sample = {"adm1_code": "32", "adm1_name": p["province_name"], "adm2_code": p["parent_code"],
                  "adm2_name": p["parent_name"] if p["parent_name"].startswith("Kota ") else "Kabupaten " + p["parent_name"],
                  "adm3_code": code, "kecamatan_name": p["district_name"]}
        counts.append({**sample, "expected_adm4": 1})
        current.append({**sample, "adm4_code": code + ".1001",
                        "desa_kelurahan_name": "Sukarasa" if code == "32.73.01" else "Fixture"})
    sources = {"identities.pdf": b"mock official evidence", "counts.pdf": b"mock district counts",
               "amendment.pdf": b"mock amendment"}
    manifest = {}
    fields = list(counts[0])[:-1]
    for scope, version in (("current", admin.CURRENT), ("historical", admin.HISTORICAL)):
        sources[scope + "_counts.csv"] = storage.csv_bytes(counts, fields + ["expected_adm4"])
        sources[scope + "_adm4.csv"] = storage.csv_bytes(current, list(current[0]))
        manifest[scope] = {"official_reference": "https://data.kemendagri.go.id/fixture", "version": version,
                           "identity_source": "identities.pdf", "count_source": "counts.pdf",
                           "amendment_source": "amendment.pdf", "review_notes": "test fixture", "reviewer": "test",
                           "sha256": {k: storage.digest(v) for k, v in sources.items()}}
    return {**sources, "evidence.json": storage.json_bytes(manifest)}, current, counts


def test_registry_complete_only_with_hashed_versions_and_every_district(evidence):
    files, _, _ = evidence
    boundary = (ROOT / storage.BOUNDARY).read_bytes()
    passed = admin.build_audit(boundary, files)
    result = weather.source_json(passed[admin.AUDIT])
    assert result["districts_matched"] == result["verified_adm4"] == 80
    assert result["comparison_counts"] == {"UNCHANGED": 80}
    assert len(storage.read_csv(passed[admin.REGISTRY])) == 80
    failed = admin.build_audit(boundary, {**files, "identities.pdf": b"changed"})
    assert admin.REGISTRY not in failed
    assert weather.source_json(failed[admin.AUDIT])["status"] == "BLOCKED"


def test_parent_and_duplicate_never_silently_pass(evidence, stage):
    _, current, counts = evidence
    first = current[0]
    bad = {**current[1], "adm2_code": "32.73"}
    other = {**current[2], "kecamatan_name": "wrong name"}
    found, _, _, errors, dupes = admin.assess(stage, [first, first, bad, other, *current[3:]],
                                              counts, admin.CURRENT, "test")
    assert dupes == [first["adm4_code"]]
    assert len(found) == 77
    assert {r["reason"] for r in errors} >= {"parent_code_mismatch", "parent_name_mismatch",
                                            "duplicate_adm4", "adm4_count_mismatch"}


def test_code_comparison_never_infers_replacement_from_matching_names(evidence):
    _, current, _ = evidence
    row = current[0]
    moved = {**row, "adm4_code": row["adm3_code"] + ".2999"}
    result = admin.compare({row["adm4_code"]: row}, {moved["adm4_code"]: moved}, complete=True)
    assert {r["status"] for r in result} == {"2022_ONLY", "2025_ONLY"}
    assert {r["status"] for r in admin.compare({}, {moved["adm4_code"]: moved}, complete=False)} == {
        "COMPARISON_INCOMPLETE"}


def weather_payload(expected, utc="2026-12-03 09:00:00", local="2026-12-03 16:00:00"):
    loc = {key: expected[field] for key, field in admin.IDENTITY}
    loc.update(lat=-6.8742274703, lon=107.5853961716, timezone="Asia/Jakarta")
    item = {"analysis_date": "2026-12-03T00:00:00", "utc_datetime": utc, "local_datetime": local,
            "t": 22.5, "hu": 80, "tp": None, "ws": 0, "vs_text": None, "time_index": "9-10"}
    return {"lokasi": loc, "data": [{"lokasi": {**loc, "timezone": "+0700"}, "cuaca": [[item]]}]}


def sukarasa(evidence):
    return next(r for r in evidence[1] if r["adm4_code"] == ADM4)


def test_official_astanaanyar_rename_preserves_district_identity(evidence, stage):
    old = next(row for row in evidence[1] if row["adm3_code"] == "32.73.10")
    current = {**old, "kecamatan_name": "Astanaanyar"}
    assert admin.check_parent(current, stage) is None
    assert admin.place_name("32.73.11", "Astana Anyar") != admin.place_name("32.73.11", "Astanaanyar")

    location = weather_payload(old)["lokasi"]
    assert weather.location(location, current) == (107.5853961716, -6.8742274703)
    location["adm3"] = "32.73.11"
    with pytest.raises(weather.BadLocation, match="adm3 mismatch"):
        weather.location(location, current)


def test_official_mekar_jaya_rename_respects_archived_identity_rules(evidence):
    row = next(row for row in evidence[1] if row["adm3_code"] == "32.73.23")
    current = {**row, "adm4_code": "32.73.23.1004", "desa_kelurahan_name": "Mekar Jaya"}
    old = {**current, "desa_kelurahan_name": "Mekarmulya"}
    location = weather_payload(old)["lokasi"]
    assert weather.location(location, current) == (107.5853961716, -6.8742274703)
    with pytest.raises(weather.BadLocation, match="desa mismatch"):
        weather.location(location, current, identity_version=1)
    location["adm4"] = "32.73.23.1005"
    with pytest.raises(weather.BadLocation, match="adm4 mismatch"):
        weather.location(location, current)


def test_official_extract_keeps_wrapped_cisaranten_bina_harapan():
    page = SimpleNamespace(number=1571, get_text=lambda:
                           "32.73.24.1002\n 2 Cisaranten Bina \nHarapan\n \n32.73.24.1003\n 3 Cisaranten Kulon\n")
    villages, _, _ = extract([page])
    assert [row["desa_kelurahan_name"] for row in villages] == ["Cisaranten Bina Harapan", "Cisaranten Kulon"]


def test_flatten_time_axes_extras_null_and_different_cycles(evidence):
    expected = sukarasa(evidence)
    doc = weather_payload(expected)
    item = doc["data"][0]["cuaca"][0][0]
    doc["data"][0]["cuaca"].append([dict(item, analysis_date="2026-12-03T06:00:00", tp=0)])
    rows, raw, groups = weather.flatten(storage.json_bytes(doc), expected)
    assert groups == [1, 1]
    assert len(weather.deduplicate(rows)[0]) == 2
    assert rows[0]["valid_wib"] == "2026-12-03T16:00:00+07:00"
    assert rows[0]["valid_utc"] == "2026-12-03T09:00:00Z"
    assert rows[0]["precipitation_raw"] is None and rows[1]["precipitation_raw"] == 0
    assert rows[0]["precipitation_unit"] is None and rows[0]["vs_text"] is None
    assert rows[0]["extra_fields_json"] == '{"time_index":"9-10"}'
    assert {r["field"]: r for r in weather.variable_audit(raw)}["tp"]["missing_pct"] == 50


def test_duplicates_conflicts_location_and_timestamp_rejection(evidence):
    expected = sukarasa(evidence)
    doc = weather_payload(expected)
    group = doc["data"][0]
    group["cuaca"][0] *= 2
    rows, _, _ = weather.flatten(storage.json_bytes(doc), expected)
    assert tuple(map(len, weather.deduplicate(rows)[:2])) == (1, 0)
    assert weather.deduplicate(rows)[2] == 1
    group["cuaca"][0][-1] = {**group["cuaca"][0][0], "tp": 1}
    rows, _, _ = weather.flatten(storage.json_bytes(doc), expected)
    assert tuple(map(len, weather.deduplicate(rows)[:2])) == (0, 2)
    group["cuaca"][0][0]["local_datetime"] = "2026-12-03 16:03:00"
    with pytest.raises(ValueError, match="axes disagree"):
        weather.flatten(storage.json_bytes(doc), expected)
    group["lokasi"]["adm2"] = "32.04"
    with pytest.raises(weather.BadLocation, match="adm2 mismatch"):
        weather.flatten(storage.json_bytes(doc), expected)
    with pytest.raises(ValueError, match="Duplicate JSON"):
        weather.source_json(b'{"tp":0,"tp":1}')


class Clock:
    def __init__(self):
        self.offset = 0

    def monotonic(self):
        return self.offset

    def sleep(self, seconds):
        self.offset += seconds

    def now(self):
        return datetime(2026, 12, 3, 6, tzinfo=timezone.utc) + timedelta(seconds=self.offset)


class Session:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def get(self, url, **config):
        self.calls.append((url, config))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def reply(status, body, **headers):
    return SimpleNamespace(status_code=status, content=body, headers=headers)


def mock_client(responses):
    clock = Clock()
    session = Session(responses)
    return http.Client(session, sleep=clock.sleep, monotonic=clock.monotonic, clock=clock.now)


def test_http_429_backoff_logs_all_bodies_and_resume_is_idempotent(tmp_path):
    client = mock_client([reply(429, b"slow", **{"Retry-After": "4"}), reply(503, b"err"), reply(200, b"original\r\n")])
    root = tmp_path / "raw"
    journal = root / "job"
    first = http.fetch(client, root, journal, http.WEATHER_URL, params={"adm4": ADM4})
    second = http.fetch(client, root, journal, http.WEATHER_URL, params={"adm4": ADM4})
    assert first == second
    assert [meta["http_status"] for meta, _ in second] == [429, 503, 200]
    assert [body for _, body in second] == [b"slow", b"err", b"original\r\n"]
    assert len(client.session.calls) == 3
    assert client.session.calls[0][1]["timeout"] == http.TIMEOUT
    stamps = [datetime.fromisoformat(meta["requested_at_utc"]) for meta, _ in second]
    assert stamps[1] - stamps[0] >= timedelta(seconds=4)
    assert stamps[2] - stamps[1] >= timedelta(seconds=2)


def test_retry_after_defers_all_products_and_404_no_retry(tmp_path):
    client = mock_client([reply(429, b"rate", **{"Retry-After": "360"}), reply(404, b"gone")])
    with pytest.raises(http.Deferred):
        http.fetch(client, tmp_path, tmp_path / "weather", http.WEATHER_URL)
    with pytest.raises(http.Deferred):
        http.fetch(client, tmp_path, tmp_path / "rss", http.RSS_URL, suffix="xml")
    assert len(client.session.calls) == 1
    client.sleep(360)
    assert http.fetch(client, tmp_path, tmp_path / "rss", http.RSS_URL, suffix="xml")[-1][0]["http_status"] == 404
    assert len(client.session.calls) == 2
    assert http.retry_after("Thu, 03 Dec 2026 07:00:00 GMT", Clock().now()) == 3600


def test_http_timeout_is_logged_without_raw_body(tmp_path):
    client = mock_client([requests.Timeout(), reply(200, b"ok")])
    records = http.fetch(client, tmp_path, tmp_path / "job", http.RSS_URL, suffix="xml")
    assert records[0][1] is None and records[0][0]["error"] == "Timeout"
    assert records[0][0]["responded_at_utc"] is None
    assert records[1][1] == b"ok"


CAP_BODY = b"""<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
<identifier>test-1</identifier><sender>BMKG</sender><sent>2026-12-03T13:00:00+07:00</sent>
<status>Actual</status><msgType>Alert</msgType>
<info><senderName>BMKG</senderName><event>Thunderstorm</event><severity>Moderate</severity>
<urgency>Immediate</urgency><certainty>Likely</certainty><expires>2026-12-03T14:00:00+07:00</expires>
<area><areaDesc>Only area description</areaDesc>
<polygon>-7,107 -7,108 -6,108 -6,107 -7,107</polygon>
<polygon>-7,107 -6,108 -7,108 -6,107 -7,107</polygon>
</area><area><areaDesc>No geometry</areaDesc></area></info></alert>"""


def test_cap_polygon_intersection_touch_and_unresolved():
    alert, info, areas = nowcast.parse_cap(CAP_BODY)
    assert alert["sent_utc"] == "2026-12-03T06:00:00Z"
    assert info[0]["expires_utc"] == "2026-12-03T07:00:00Z"
    geometries = {
        "overlap": ({"district_name": "overlap"}, box(107.2, -6.9, 107.3, -6.8)),
        "touch": ({"district_name": "touch"}, box(108, -6.9, 108.4, -6.8)),
    }
    hits, unresolved, validation = nowcast.impacts(areas[0], geometries)
    assert [r["district_code"] for r in hits] == ["overlap"]
    assert validation[0]["touch_only_count"] == 1
    assert len(unresolved) == 1 and unresolved[0]["polygon_index"] == 1
    assert nowcast.impacts(areas[1], geometries)[1][0]["reason"] == "no_polygon_or_validated_area_identity"


def test_rss_cap_download_is_separate_strict_and_hash_checked(tmp_path):
    canonical(tmp_path)
    url = http.RSS_URL + "/mock_alert.xml"
    feed = f"""<rss><channel><item><link>{url}</link></item><item><link>{url}</link></item>
               <item><link>https://example.com/mock_alert.xml</link></item></channel></rss>""".encode()
    client = mock_client([reply(200, feed), reply(200, CAP_BODY)])
    path = nowcast.new_run(tmp_path)
    nowcast.collect(tmp_path, path, client)
    val = nowcast.validate(tmp_path, path, write=True)
    assert val["rss_items"] == 3 and val["unique_official_cap_links"] == val["cap_http_200"] == 1
    assert val["cap_parsed"] == 1 and len(client.session.calls) == 2
    assert val == nowcast.validate(tmp_path, path)
    raw = path / nowcast.cap_job(url) / "attempt_01/response.xml"
    raw.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        nowcast.validate(tmp_path, path)
    with pytest.raises(ValueError, match="DTD"):
        nowcast.parse_rss(b"<!DOCTYPE rss><rss/>")


def canonical(tmp_path):
    target = tmp_path / storage.BOUNDARY
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((ROOT / storage.BOUNDARY).read_bytes())


def test_full_collection_cannot_use_blocked_registry_or_missing_smoke(tmp_path, evidence):
    canonical(tmp_path)
    aid, _ = admin.audit(tmp_path)
    with pytest.raises(ValueError, match="registry is blocked"):
        weather.new_run(tmp_path, aid, "weather")
    src = storage.publish(tmp_path, "mock_sources", evidence[0])
    aid, verified = admin.audit(tmp_path, src)
    assert verified["status"] == "VERIFIED"
    assert (tmp_path / storage.PROCESSED / admin.REGISTRY).exists()
    with pytest.raises(ValueError, match="passing --smoke-id"):
        weather.new_run(tmp_path, aid, "weather")


def test_smoke_mocks_all_four_then_full_plan_is_immutable(tmp_path, evidence, stage):
    canonical(tmp_path)
    aid, _ = admin.audit(tmp_path, storage.publish(tmp_path, "mock_sources", evidence[0]))
    smoke = weather.new_run(tmp_path, aid, "smoke")
    plan = weather.source_json(storage.read_bundle(smoke / "plan")["manifest.json"])
    assert plan["requested_adm4"][0] == ADM4 and len(plan["requested_adm4"]) == 4
    assert {code[:5] for code in plan["requested_adm4"]} == set(nowcast.PARENTS)
    by_code = {row["adm4_code"]: row for row in evidence[1]}
    responses = []
    for code in plan["requested_adm4"]:
        payload = weather_payload(by_code[code])
        point = stage[code.rsplit(".", 1)[0]][1].representative_point()
        for loc in (payload["lokasi"], payload["data"][0]["lokasi"]):
            loc["lat"], loc["lon"] = point.y, point.x
        responses.append(reply(200, storage.json_bytes(payload)))
    client = mock_client(responses)
    weather.collect(tmp_path, smoke, client)
    assert weather.validate(tmp_path, smoke, write=True)["smoke_passed"]
    assert weather.validate(tmp_path, smoke)["forecast_rows"] == 4
    full = weather.new_run(tmp_path, aid, "weather", smoke_id=smoke.name)
    assert len(weather.source_json(storage.read_bundle(full / "plan")["manifest.json"])["requested_adm4"]) == 80
    assert cli.report(tmp_path)["incomplete_runs"] == [full.name]


def test_preflight_is_offline_does_not_create_outputs(tmp_path, monkeypatch):
    canonical(tmp_path)
    monkeypatch.setattr(requests, "Session", lambda: pytest.fail("unexpected HTTP"))
    assert cli.main(tmp_path, ["--preflight"]) == 0
    assert not (tmp_path / storage.RAW).exists()
    assert not (tmp_path / storage.PROCESSED).exists()


def test_atomic_bundle_cannot_be_overwritten(tmp_path):
    p = storage.publish(tmp_path, "immutable", {"raw.json": b"\r\noriginal\n"})
    with pytest.raises(FileExistsError):
        storage.publish(tmp_path, "immutable", {"raw.json": b"oops"})
    assert storage.read_bundle(p)["raw.json"] == b"\r\noriginal\n"


def test_atomic_bundle_retries_temporary_windows_rename_denial(tmp_path, monkeypatch):
    rename = storage.os.rename
    attempts = []
    delays = []

    def temporarily_locked(source, destination):
        attempts.append((source, destination))
        if len(attempts) == 1:
            error = PermissionError("temporary directory lock")
            error.winerror = 5
            raise error
        rename(source, destination)

    monkeypatch.setattr(storage.os, "rename", temporarily_locked)
    monkeypatch.setattr(storage, "sleep", delays.append)
    path = storage.publish(tmp_path, "immutable", {"raw.json": b"original"})
    assert len(attempts) == 2 and len(delays) == 1
    assert storage.read_bundle(path) == {"raw.json": b"original"}
