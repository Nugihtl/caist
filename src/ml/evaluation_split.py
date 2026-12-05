"""Split the full H+1 panel and reproduce the approved Stage 6B audit."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pandas as pd

from src.ml.feature_contract import feature_contract_spec
from src.ml.target_engineering import REQUIRED_COLUMNS, STAGE4_PANEL, TARGET_STATUSES, build_next_day_targets

LABEL_RADIUS_DAYS = 3
SPLIT_NAMES = ("train", "validation", "locked_test")
KEY_COLUMNS = ("district_code", "target_date")


@dataclass(frozen=True)
class DateWindow:
    start: date
    end: date

    def __post_init__(self) -> None:
        if type(self.start) is not date or type(self.end) is not date or self.start > self.end:
            raise ValueError("Batas split harus tanggal kalender valid dengan start <= end.")


@dataclass(frozen=True)
class SplitProtocol:
    train: DateWindow
    validation: DateWindow
    locked_test: DateWindow

    def windows(self) -> tuple[DateWindow, DateWindow, DateWindow]:
        return self.train, self.validation, self.locked_test

    def __post_init__(self) -> None:
        windows = self.windows()
        if not all(isinstance(window, DateWindow) for window in windows):
            raise ValueError("Konfigurasi split memerlukan tiga DateWindow.")
        for left, right in zip(windows, windows[1:]):
            if (right.start - left.end).days <= 2 * LABEL_RADIUS_DAYS:
                raise ValueError(
                    "Split tidak kronologis atau jendela label inklusif ±3 hari saling tumpang tindih."
                )


APPROVED_PROTOCOL = SplitProtocol(
    DateWindow(date(2019, 1, 4), date(2022, 12, 28)),
    DateWindow(date(2023, 1, 4), date(2024, 12, 28)),
    DateWindow(date(2025, 1, 4), date(2026, 10, 27)),
)
APPROVED_SHA256 = "cea217f817d6b20650cf45af4656741a56ffb6c9d2d15925d8fe3626effaeae3"
APPROVED_TEST_KEYS_SHA256 = "1b015633de8465da971de06cafe87c9aa08a5c96c04ac9a42279a888a4b7f7fc"
# Approved tuple order: positive, pseudo-absence, unknown, unique positive dates.
APPROVED_COUNTS = {
    "train": (248, 37408, 78744, 101),
    "validation": (94, 25622, 32284, 36),
    "locked_test": (85, 19432, 33443, 27),
}
COUNT_KEYS = (*TARGET_STATUSES[:3], "unique_positive_dates")
EXCLUSION_REASONS = (
    "before_train", "embargo_train_validation", "embargo_validation_test", "after_locked_test",
)


def _counts(rows: pd.DataFrame) -> dict[str, int]:
    counts = rows["target_status"].value_counts()
    positive_dates = rows.loc[rows["target_status"].eq("reported_event"), "target_date"]
    return {
        **{status: int(counts.get(status, 0)) for status in TARGET_STATUSES},
        "total": len(rows),
        "unique_positive_dates": positive_dates.nunique(),
        "unique_target_dates": rows["target_date"].nunique(),
        "districts": rows["district_code"].nunique(),
    }


def _coverage(rows: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    return [
        dict(zip(columns, keys)) | _counts(group)
        for keys, group in rows.groupby(columns, sort=True)
    ]


def _date_ranges(dates: pd.Series) -> list[dict[str, str]]:
    days = dates.drop_duplicates().sort_values()
    blocks = days.diff().ne(pd.Timedelta(days=1)).cumsum()
    return [
        {"start": block.iloc[0].date().isoformat(), "end": block.iloc[-1].date().isoformat()}
        for _, block in days.groupby(blocks)
    ]


class EvaluationSplit:
    """Labelled development copies; locked-test access limited to keys and aggregates."""

    def __init__(self, panel: pd.DataFrame, protocol: SplitProtocol = APPROVED_PROTOCOL) -> None:
        self._protocol = protocol
        rows = build_next_day_targets(panel).sort_values(["target_date", "district_code"], ignore_index=True)
        dates = rows["target_date"]
        rows["split"] = "excluded"
        rows["exclusion_reason"] = pd.Series(pd.NA, index=rows.index, dtype="string")

        windows = protocol.windows()
        for name, window in zip(SPLIT_NAMES, windows, strict=True):
            in_window = dates.between(pd.Timestamp(window.start), pd.Timestamp(window.end))
            rows.loc[in_window, "split"] = name
        excluded = (
            dates.lt(pd.Timestamp(windows[0].start)),
            dates.gt(pd.Timestamp(windows[0].end)) & dates.lt(pd.Timestamp(windows[1].start)),
            dates.gt(pd.Timestamp(windows[1].end)) & dates.lt(pd.Timestamp(windows[2].start)),
            dates.gt(pd.Timestamp(windows[2].end)),
        )
        for reason, mask in zip(EXCLUSION_REASONS, excluded, strict=True):
            rows.loc[mask, "exclusion_reason"] = reason
        self._rows = rows

    def development_partition(self, name: str) -> pd.DataFrame:
        if name not in ("train", "validation"):
            raise ValueError("Hanya train dan validation yang mempunyai akses label melalui API pengembangan.")
        return self._rows.loc[self._rows["split"].eq(name)].drop(columns=["split", "exclusion_reason"]).copy()

    def locked_test_keys(self) -> pd.DataFrame:
        return self._rows.loc[self._rows["split"].eq("locked_test"), list(KEY_COLUMNS)].copy()

    def audit(self) -> dict[str, Any]:
        rows = self._rows.assign(target_year=self._rows["target_date"].dt.year)
        regions = ["parent_code", "parent_name"]
        splits = {}
        radius = timedelta(days=LABEL_RADIUS_DAYS)
        for name, bounds in zip(SPLIT_NAMES, self._protocol.windows(), strict=True):
            subset = rows.loc[rows["split"].eq(name)]
            splits[name] = {
                "target_start": bounds.start.isoformat(),
                "target_end": bounds.end.isoformat(),
                "label_window_start": (bounds.start - radius).isoformat(),
                "label_window_end": (bounds.end + radius).isoformat(),
                "counts": _counts(subset),
                "by_year": _coverage(subset, ["target_year"]),
                "by_parent": _coverage(subset, regions),
                "by_year_and_parent": _coverage(subset, ["target_year", *regions]),
            }
        exclusions = {}
        for reason in EXCLUSION_REASONS:
            subset = rows.loc[rows["exclusion_reason"].eq(reason)]
            exclusions[reason] = {"target_date_ranges": _date_ranges(subset["target_date"]), "counts": _counts(subset)}
        keys_csv = self.locked_test_keys().to_csv(
            index=False, date_format="%Y-%m-%d", lineterminator="\n",
        )
        return {
            "rows": len(rows),
            "label_radius_days": LABEL_RADIUS_DAYS,
            "splits": splits,
            "exclusions": exclusions,
            "locked_test_keys_sha256": hashlib.sha256(keys_csv.encode("utf-8")).hexdigest(),
        }


def verify_approved_audit(report: dict[str, Any]) -> None:
    """Fail explicitly on drift; do not silently re-pin the Phase 1 protocol."""
    for name, expected in APPROVED_COUNTS.items():
        counts = report["splits"][name]["counts"]
        actual = tuple(counts[key] for key in COUNT_KEYS)
        if actual != expected or counts["total"] != sum(expected[:3]):
            raise ValueError(
                f"Hitungan {name} berbeda dari audit Phase 1: aktual {counts}; "
                f"ekspektasi {dict(zip(COUNT_KEYS, expected))}. Selidiki perbedaan sebelum melanjutkan."
            )
    if report["locked_test_keys_sha256"] != APPROVED_TEST_KEYS_SHA256:
        raise ValueError("Kunci locked test berubah dari partisi yang disetujui. Audit ulang diperlukan.")


def main() -> None:
    """Audit the approved split on the pinned full Stage 4 CSV; write no files."""
    argparse.ArgumentParser(description=main.__doc__).parse_args()
    snapshot = STAGE4_PANEL.read_bytes()
    sha256 = hashlib.sha256(snapshot).hexdigest()
    if sha256 != APPROVED_SHA256:
        raise ValueError(f"SHA-256 panel berubah: {sha256}, diharapkan {APPROVED_SHA256}. Audit ulang diperlukan.")
    panel = pd.read_csv(
        io.BytesIO(snapshot),
        usecols=lambda name: name in (*REQUIRED_COLUMNS, "boundary_version"),
        dtype={name: "string" for name in ("district_code", "parent_code", "flood_label", "boundary_version")},
    )
    report = EvaluationSplit(panel).audit()
    verify_approved_audit(report)
    print(json.dumps({
        "dataset": "data/processed/fitur_harian_kecamatan.csv",
        "dataset_sha256": sha256,
        "approved_counts_verified": True,
        "feature_contract": feature_contract_spec(),
        **report,
    }, indent=2))


if __name__ == "__main__":
    main()
