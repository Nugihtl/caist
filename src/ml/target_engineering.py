"""Build and audit retrospective H+1 target candidates, without model fitting."""

from __future__ import annotations

import argparse
import json
from typing import Any

import pandas as pd

from config.settings import DATA_DIR

STAGE4_PANEL = DATA_DIR / "processed" / "fitur_harian_kecamatan.csv"
LABELS = {1: "reported_event", 0: "pseudo_absence_hydro", -1: "unknown_no_report"}
TARGET_STATUSES = (*LABELS.values(), "missing_target_date", "end_of_series", "boundary_change")
REGION_COLUMNS = ("district_code", "district_name", "parent_code", "parent_name")
REQUIRED_COLUMNS = (*REGION_COLUMNS, "date", "flood_label", "label_status")

# Explicit lists: a new/renamed input column is not implicitly a feature.
COLUMN_ROLES = {
    "identifier_or_metadata": (
        "district_code", "district_name", "parent_code", "parent_name", "province_name",
        "date", "boundary_version", "feature_date", "target_date",
    ),
    "excluded_label_or_outcome": (
        "flood_event_rows", "flood_reported", "flood_label", "label_status",
        "flood_next_day", "target_status",
    ),
    "historical_rain_requires_as_of_proof": ("precipitation_mm_day", "rain_3day_mm"),
    "static_requires_vintage_review": (
        "elevation_mean_m", "elevation_median_m", "elevation_p10_m", "slope_mean_deg",
        "landcover_10_tree_cover_share", "landcover_20_shrubland_share",
        "landcover_30_grassland_share", "landcover_40_cropland_share",
        "landcover_50_built_up_share", "landcover_60_bare_sparse_vegetation_share",
        "landcover_70_snow_ice_share", "landcover_80_permanent_water_share",
        "landcover_90_herbaceous_wetland_share", "landcover_95_mangroves_share",
        "landcover_100_moss_lichen_share", "river_length_km", "river_density_km_per_km2",
        "representative_point_to_river_km",
    ),
    "excluded_quality_control": ("chirps_pixel_count", "landcover_share_sum"),
}


def audit_feature_columns(columns: pd.Index) -> dict[str, list[str]]:
    """Classify known columns; anything unregistered stays excluded pending review."""
    roles = {column: role for role, names in COLUMN_ROLES.items() for column in names}
    result: dict[str, list[str]] = {role: [] for role in COLUMN_ROLES}
    result["excluded_unreviewed"] = []
    for column in columns:
        result[roles.get(column, "excluded_unreviewed")].append(str(column))
    return result


def _validate_panel(panel: pd.DataFrame) -> pd.DataFrame:
    if not panel.columns.is_unique:
        raise ValueError("Nama kolom panel harus unik.")
    missing = set(REQUIRED_COLUMNS) - set(panel.columns)
    if missing:
        raise ValueError(f"Kolom wajib panel tidak tersedia: {sorted(missing)}.")
    if panel.empty:
        raise ValueError("Panel harian kosong.")

    boundary_columns = ["boundary_version"] if "boundary_version" in panel else []
    source = panel.loc[:, [*REQUIRED_COLUMNS, *boundary_columns]].copy()
    for column in (*REGION_COLUMNS, "label_status", *boundary_columns):
        values = source[column].astype("string").str.strip()
        if values.isna().any() or values.eq("").any():
            raise ValueError(f"Kolom {column} tidak boleh kosong.")
        source[column] = values

    dates = source["date"].astype("string")
    parsed = pd.to_datetime(dates, format="%Y-%m-%d", errors="coerce")
    if not dates.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", na=False).all() or parsed.isna().any():
        raise ValueError("Tanggal panel harus berupa hari kalender valid dengan format YYYY-MM-DD.")
    source["date"] = parsed
    duplicated = source.duplicated(["district_code", "date"], keep=False)
    if duplicated.any():
        example = source.loc[duplicated, ["district_code", "date"]].iloc[0]
        raise ValueError(f"Kunci kecamatan-tanggal duplikat: {example.district_code}, {example.date.date()}.")

    labels = source["flood_label"].astype("string").map({str(code): code for code in LABELS})
    if labels.isna().any():
        raise ValueError("flood_label wajib bernilai -1, 0, atau 1; nilai kosong tidak diizinkan.")
    if not source["label_status"].eq(labels.map(LABELS)).all():
        raise ValueError("label_status tidak konsisten dengan flood_label.")
    source["flood_label"] = labels.astype("Int8")
    return source


def build_next_day_targets(panel: pd.DataFrame) -> pd.DataFrame:
    """Join each row of the full Stage 4 panel to the same district at date + 1."""
    source = _validate_panel(panel)
    boundary_columns = ["boundary_version"] if "boundary_version" in source else []
    identity = ["district_name", "parent_code", *boundary_columns]
    origins = source.drop(columns=["flood_label", "label_status"]).rename(columns={"date": "feature_date"})
    origins["target_date"] = origins["feature_date"] + pd.Timedelta(days=1)
    origins["_series_end"] = origins.groupby("district_code")["feature_date"].transform("max")
    lookup = source[["district_code", "date", *identity, "flood_label", "label_status"]].rename(
        columns={"date": "target_date", "flood_label": "flood_next_day",
                 "label_status": "target_status", **{column: f"_target_{column}" for column in identity}}
    )
    result = origins.merge(lookup, on=["district_code", "target_date"], how="left", validate="one_to_one")
    matched = result["flood_next_day"].notna()
    changed = matched & result[identity].ne(
        result[[f"_target_{column}" for column in identity]].set_axis(identity, axis=1)
    ).fillna(False).any(axis=1)
    end_of_series = result["target_date"] > result["_series_end"]
    result["target_status"] = (
        result["target_status"]
        .mask(~matched & ~end_of_series, "missing_target_date")
        .mask(~matched & end_of_series, "end_of_series")
        .mask(changed, "boundary_change")
    )
    result["flood_next_day"] = result["flood_next_day"].mask(changed)
    return result[[*REGION_COLUMNS, *boundary_columns,
                   "feature_date", "target_date", "flood_next_day", "target_status"]]


def summarize_targets(targets: pd.DataFrame) -> dict[str, Any]:
    """Count every status, including zero positives, by target year and origin region."""
    counted = targets.assign(target_year=targets["target_date"].dt.year, _all="all")

    def grouped(columns: list[str]) -> list[dict[str, Any]]:
        counts = (
            counted.groupby([*columns, "target_status"]).size().unstack(fill_value=0)
            .reindex(columns=TARGET_STATUSES, fill_value=0)
        )
        counts["total"] = counts.sum(axis=1)
        counts["proxy_binary_rows"] = counts["reported_event"] + counts["pseudo_absence_hydro"]
        return counts.reset_index().to_dict(orient="records")

    return {
        "overall": {key: value for key, value in grouped(["_all"])[0].items() if key != "_all"},
        "by_target_year": grouped(["target_year"]),
        "by_parent": grouped(["parent_code", "parent_name"]),
        "by_target_year_and_parent": grouped(["target_year", "parent_code", "parent_name"]),
    }


def audit_target_date_rain(panel: pd.DataFrame, targets: pd.DataFrame) -> list[dict[str, Any]]:
    """Describe the Stage 4 dry-day selection effect, never expose H+1 rain as features."""
    rain_columns = ["precipitation_mm_day", "rain_3day_mm"]
    rain = panel[["district_code", "date", *rain_columns]].rename(columns={"date": "target_date"})
    rain["district_code"] = rain["district_code"].astype("string").str.strip()
    rain["target_date"] = pd.to_datetime(rain["target_date"], format="%Y-%m-%d")

    # Only statuses backed by an accepted target row belong in this comparison.
    matched = targets.loc[targets["target_status"].isin(LABELS.values()),
                          ["district_code", "target_date", "target_status"]]
    compared = matched.merge(rain, on=["district_code", "target_date"], how="left", validate="one_to_one")
    daily, trailing = (pd.to_numeric(compared[column], errors="coerce") for column in rain_columns)
    available = (daily.ge(0) & daily.lt(float("inf")) & trailing.ge(0) & trailing.lt(float("inf"))).fillna(False)
    # Existing Stage 4 thresholds describe the weather component only, not the event guard.
    dry = (daily.lt(5) & trailing.lt(10)).fillna(False)
    counts = compared.assign(
        meets_dry_component=available & dry,
        does_not_meet_dry_component=available & ~dry,
        rain_unavailable=~available,
    ).groupby("target_status")[["meets_dry_component", "does_not_meet_dry_component", "rain_unavailable"]].sum()
    return counts.reindex(LABELS.values(), fill_value=0).reset_index().to_dict(orient="records")


def main() -> None:
    """Print a JSON audit of the canonical full Stage 4 CSV; write no files."""
    argparse.ArgumentParser(description=main.__doc__).parse_args()
    panel = pd.read_csv(
        STAGE4_PANEL,
        dtype={column: "string" for column in ("district_code", "parent_code", "boundary_version", "flood_label")},
    )
    targets = build_next_day_targets(panel)
    report = summarize_targets(targets)
    report["source"] = STAGE4_PANEL.relative_to(DATA_DIR.parent).as_posix()
    report["rows"] = len(targets)
    report["boundary_version_provided"] = "boundary_version" in panel
    report["feature_column_audit"] = audit_feature_columns(panel.columns)
    report["target_date_rain_audit"] = audit_target_date_rain(panel, targets)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
