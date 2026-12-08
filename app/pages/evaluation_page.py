"""Present the historical H+1 and ECMWF rainfall evaluations."""

from __future__ import annotations

from datetime import date
import json
import logging
import math

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from app.widgets.data_table import DataTable, highlight_table, table_panel
from app.widgets.empty_state import EmptyStateWidget
from app.widgets.rainfall_histogram import RainfallHistogram
from app.widgets.summary_card import SummaryCard
from config.settings import ROOT_DIR
from src.data import ecmwf_forecast_archive as archive
from src.data.ecmwf_backtest_metrics import correlation, numeric, wilcoxon_against_climatology
from src.gis.map_data import H1_INDEX_GROUPS
from src.ml.h1_unified import load_model, load_score_bands


logger = logging.getLogger(__name__)
_RAIN_LEADS = (0, 24, 48)
_CORRELATION_COLUMNS = {"pearson": 2, "spearman": 3, "kendall": 4}


def _detail(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("pageDetail")
    label.setWordWrap(True)
    return label


def _date_rows(model: dict, test: dict) -> list[tuple[str, ...]]:
    """Read the per-date category counts tied to the evaluation's model."""
    try:
        bands = load_score_bands(model)
        if bands is None:
            return []
        dates = bands["test"]["dates"]
        counts = [row["reported_counts"] for row in dates.values()]
        if len(dates) != test["dates"] or not counts or any(
            len(row) != len(H1_INDEX_GROUPS) or any(type(count) is not int or count < 0 for count in row)
            for row in counts
        ):
            return []
        totals = [sum(column) for column in zip(*counts, strict=True)]
        if sum(totals) != test["village_days"]:
            return []
        rows = [
            (
                date.fromisoformat(day).strftime("%d/%m/%Y"),
                str(sum(entry["reported_counts"])),
                *map(str, entry["reported_counts"]),
            )
            for day, entry in sorted(dates.items())
        ]
        rows.append(("Total", str(sum(totals)), *map(str, totals)))
        return rows
    except (AttributeError, OSError, KeyError, TypeError, ValueError):
        return []


def _rainfall_archive_pairs(evaluation):
    files = archive.verified_files(evaluation)
    period = json.loads(files["quality_report.json"])["study_period"]
    if not isinstance(period, list) or len(period) != 2:
        raise ValueError("Periode evaluasi harus berisi tanggal awal dan akhir.")
    for day in period:
        date.fromisoformat(day)
    records = archive.read_csv(files["forecast_verification.csv"])
    pairs_by_lead = {lead: [] for lead in _RAIN_LEADS}
    for row in records:
        if row["method"] != "mir" or not row["weighted_mm"] or not row["chirps_mm"]:
            continue
        lead = int(row["lead_start_hours"])
        if lead in pairs_by_lead:
            forecast, reference = float(row["weighted_mm"]), float(row["chirps_mm"])
            if not all(math.isfinite(value) and value >= 0 for value in (forecast, reference)):
                raise ValueError("Total hujan harus berupa nilai hingga dan nonnegatif.")
            climatology = float(row.get("climatology_mm") or "nan")
            pairs_by_lead[lead].append({
                "weighted_mm": forecast,
                "chirps_mm": reference,
                "climatology_mm": climatology if math.isfinite(climatology) and climatology >= 0 else None,
                "event_group": (row.get("event_group") or "").strip(),
            })
    if not any(pairs_by_lead.values()):
        raise ValueError("Arsip evaluasi tidak berisi pasangan hujan MIR.")
    return pairs_by_lead, period


def _rainfall_evaluation(root=ROOT_DIR):
    """Read the newest usable V5 evaluation without accepting unverified data."""
    studies = root / "data/CAIST_BACKTEST_V5"
    evaluations = sorted(studies.glob("study_*/evaluations/evaluation_*"),
                         key=lambda path: path.name, reverse=True)
    for evaluation in evaluations:
        try:
            return _rainfall_archive_pairs(evaluation)
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("Evaluasi hujan %s gagal dibaca: %s", evaluation.name, error)
    return None


class EvaluationPage(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("pageScrollArea")
        self.scroll_area.setWidgetResizable(True)
        root.addWidget(self.scroll_area)

        content = QWidget()
        content.setObjectName("pageContainer")
        self.scroll_area.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)

        self.metrics_table = DataTable(
            ["Model", "Persentil peringkat ↑", "Masuk 10 besar ↑"],
            numeric_columns=(1, 2), visible_rows=2, highlightable=True,
        )
        self.metrics_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ranking_target = self.metrics_table
        self.dates_table = None
        try:
            model = load_model()
            evaluation = model["evaluation"]
            test = evaluation["test"]
            scores = test["scores"]
            model_rows = [
                (
                    label,
                    f"{100 * scores[key]['mean_percentile']:.2f}",
                    f"{100 * scores[key]['top_10_fraction']:.2f}%",
                )
                for key, label in (("combined_h1", "Gabungan H+1"), ("history", "Riwayat BNPB saja"))
                if key in scores
            ]
            if "combined_h1" not in scores:
                raise ValueError("Metrik H+1 tidak tersedia.")
            coverage = [
                (test["dates"], "Tanggal uji"),
                (test["village_days"], "Pasangan desa–tanggal terlapor"),
                (len(model["villages"]), "Wilayah pembanding per tanggal"),
            ]
        except (OSError, KeyError, TypeError, ValueError):
            self.metrics_table.setParent(content)
            self.metrics_table.hide()
            self._ranking_target = EmptyStateWidget(
                title="Laporan uji belum tersedia",
                subtitle="Metrik akan ditampilkan setelah laporan model H+1 dapat dibaca.",
            )
            layout.addWidget(self._ranking_target)
            self._add_rainfall_evaluation(layout)
            layout.addStretch()
            return

        episodes = test.get("episodes")
        if episodes is not None:
            coverage.insert(2, (episodes, "Kelompok kejadian"))
        cards = QHBoxLayout()
        cards.setSpacing(10)
        for count, label in coverage:
            cards.addWidget(SummaryCard(str(count), label), stretch=1)
        layout.addLayout(cards)

        sample_note = "Kasus uji berasal dari laporan BNPB yang dicocokkan ke desa atau kelurahan pada tanggal kejadian."
        if evaluation.get("reused_2026_dates"):
            sample_note += " Tanggal uji 2026 juga dipakai dalam studi CAIST sebelumnya."
        layout.addWidget(_detail(sample_note))

        ranking_title = QLabel("Perbandingan peringkat")
        ranking_title.setObjectName("sectionTitle")
        layout.addWidget(ranking_title)
        self.metrics_table.setRowCount(len(model_rows))
        for row, values in enumerate(model_rows):
            self.metrics_table.set_row(row, values)
        layout.addWidget(table_panel(self.metrics_table))
        layout.addWidget(_detail(
            "Gabungan H+1 memakai riwayat BNPB, prakiraan hujan ECMWF, elevasi, tutupan lahan, "
            "dan pembacaan sungai jika tersedia."
        ))
        layout.addWidget(_detail(
            "Persentil peringkat menunjukkan posisi wilayah terlapor. Nilai 100 berarti urutan pertama dan "
            "0 berarti urutan terakhir. Masuk 10 besar mengukur seberapa sering wilayah terlapor berada di "
            "10 urutan pertama. Kedua metrik dirata-ratakan per tanggal, lalu per kelompok kejadian."
        ))

        dates_title = QLabel("Rincian tanggal uji")
        dates_title.setObjectName("sectionTitle")
        layout.addWidget(dates_title)
        rows = _date_rows(model, test)
        if rows:
            layout.addWidget(_detail(
                "Jumlah desa dan kelurahan terlapor menurut kelas indeks Gabungan H+1 pada setiap tanggal."
            ))
            headers = ["Tanggal (WIB)", "Terlapor", *(label for label, _ in H1_INDEX_GROUPS)]
            self.dates_table = DataTable(
                headers, numeric_columns=tuple(range(1, len(headers))), visible_rows=len(rows),
            )
            self.dates_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.dates_table.setRowCount(len(rows))
            for row, values in enumerate(rows):
                self.dates_table.set_row(row, values)
            layout.addWidget(table_panel(self.dates_table))
        else:
            layout.addWidget(_detail("Rincian per tanggal belum tersedia untuk model ini."))

        layout.addWidget(_detail(
            "Peluang banjir dan tingkat alarm keliru memerlukan data yang juga mencakup periode bebas "
            "banjir terverifikasi."
        ))
        self._add_rainfall_evaluation(layout)
        layout.addStretch()

    def _add_rainfall_evaluation(self, layout):
        title = QLabel("Evaluasi prakiraan hujan ECMWF")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self._rainfall_layout = QVBoxLayout()
        layout.addLayout(self._rainfall_layout)
        self._rainfall_status = _detail("")
        self._rainfall_layout.addWidget(self._rainfall_status)
        self._rainfall_retry = QPushButton("Muat ulang hasil evaluasi hujan")
        self._rainfall_retry.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._rainfall_retry.clicked.connect(self._load_rainfall_evaluation)
        self._rainfall_layout.addWidget(self._rainfall_retry)
        self.rainfall_table = None
        self.rainfall_histogram = RainfallHistogram(_RAIN_LEADS)
        layout.addWidget(self.rainfall_histogram)
        self._add_rainfall_wilcoxon(layout)
        self._load_rainfall_evaluation()

    def _load_rainfall_evaluation(self):
        evaluation = _rainfall_evaluation()
        if evaluation is None:
            self._rainfall_status.setText("Arsip evaluasi hujan belum bisa dibaca.")
            return
        pairs_by_lead, period = evaluation
        self._rainfall_status.setText(
            f"Perbandingan ECMWF dan CHIRPS, {period[0]}–{period[1]}, metode MIR dan hari UTC. "
            "Sampel diperkaya hari banjir dan hari basah."
        )
        self._rainfall_retry.hide()
        self.rainfall_table = DataTable(
            ["Lead", "Pasangan", "Pearson", "Spearman", "Kendall τ-b"],
            numeric_columns=(1, 2, 3, 4), visible_rows=3, highlightable=True,
        )
        self.rainfall_table.setRowCount(len(_RAIN_LEADS))
        errors_by_lead = {}
        for index, lead in enumerate(_RAIN_LEADS):
            pairs = pairs_by_lead[lead]
            forecast = numeric(pairs, "weighted_mm")
            reference = numeric(pairs, "chirps_mm")
            values = (
                correlation(forecast, reference),
                correlation(forecast, reference, spearman=True),
                correlation(forecast, reference, kendall=True),
            )
            self.rainfall_table.set_row(index, (
                f"{lead}–{lead + 24} jam", str(len(pairs)),
                *(f"{value:.2f}" if value is not None else "—" for value in values),
            ))
            errors_by_lead[lead] = forecast - reference
        self._rainfall_layout.addWidget(table_panel(self.rainfall_table))
        self._rainfall_layout.addWidget(_detail(
            "Kendall τ-b merupakan analisis tambahan yang mengukur kesesuaian urutan hujan "
            "dan memperhitungkan nilai seri. CHIRPS adalah estimasi hujan berbasis grid."
        ))
        self.rainfall_histogram.set_errors(errors_by_lead)
        self._show_rainfall_wilcoxon(pairs_by_lead)

    def _add_rainfall_wilcoxon(self, layout):
        title = QLabel("Uji Wilcoxon signed-rank")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self._wilcoxon_status = _detail("Pasangan hujan dengan acuan historis belum tersedia untuk uji Wilcoxon.")
        layout.addWidget(self._wilcoxon_status)
        self.wilcoxon_table = DataTable(
            ["Lead", "Pasangan", "Kelompok", "Median selisih (mm)", "Statistik W", "p-value (Holm)"],
            numeric_columns=(1, 2, 3, 4, 5), visible_rows=3, highlightable=True,
        )
        self._wilcoxon_panel = table_panel(self.wilcoxon_table)
        self._wilcoxon_panel.hide()
        layout.addWidget(self._wilcoxon_panel)
        self._wilcoxon_note = _detail(
            "Uji dua sisi dengan koreksi Holm untuk tiga lead. Uji ini mengasumsikan selisih yang simetris "
            "dan kelompok yang independen. Kelompok waktu V5 belum terverifikasi independen, sehingga hasilnya eksploratif."
        )
        self._wilcoxon_note.hide()
        layout.addWidget(self._wilcoxon_note)

    def _show_rainfall_wilcoxon(self, pairs_by_lead):
        results = wilcoxon_against_climatology(pairs_by_lead)
        if not any(row["groups"] for row in results.values()):
            return
        self._wilcoxon_status.setText(
            "ECMWF dan rata-rata hujan historis kecamatan per bulan (2015–2023) dibandingkan terhadap CHIRPS. "
            "Galat absolut ECMWF dikurangi galat absolut acuan, lalu dirata-ratakan per kelompok. "
            "Median negatif berarti ECMWF cenderung lebih dekat ke CHIRPS. Median positif berpihak pada acuan."
        )
        self.wilcoxon_table.setRowCount(len(_RAIN_LEADS))
        for index, lead in enumerate(_RAIN_LEADS):
            row = results[lead]
            median, statistic, p_value = row["median_difference_mm"], row["statistic"], row["p_holm"]
            p_text = "—" if p_value is None else f"{p_value:.4g}"
            self.wilcoxon_table.set_row(index, (
                f"{lead}–{lead + 24} jam", str(row["pairs"]), str(row["groups"]),
                "—" if median is None else f"{median:.2f}",
                "—" if statistic is None else f"{statistic:g}", p_text,
            ))
        self._wilcoxon_panel.show()
        self._wilcoxon_note.show()

    def reveal_statistic(self, topic: str) -> None:
        if topic == "ranking":
            self.scroll_area.ensureWidgetVisible(self._ranking_target, 0, 60)
            highlight_table(self.metrics_table)
        elif topic in _CORRELATION_COLUMNS:
            target = self.rainfall_table or self._rainfall_status
            self.scroll_area.ensureWidgetVisible(target, 0, 60)
            if self.rainfall_table is not None:
                highlight_table(self.rainfall_table, _CORRELATION_COLUMNS[topic])
        elif topic == "histogram":
            self.scroll_area.ensureWidgetVisible(self.rainfall_histogram, 0, 16)
            self.rainfall_histogram.highlight()
        elif topic == "wilcoxon":
            target = self._wilcoxon_status if self._wilcoxon_panel.isHidden() else self.wilcoxon_table
            self.scroll_area.ensureWidgetVisible(target, 0, 80)
            highlight_table(self.wilcoxon_table)
