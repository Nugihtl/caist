"""Present the historical evaluation of the active combined H+1 model."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from app.widgets.data_table import DataTable, table_panel
from app.widgets.empty_state import EmptyStateWidget
from app.widgets.summary_card import SummaryCard
from src.gis.map_data import H1_INDEX_GROUPS
from src.ml.h1_unified import load_model, load_score_bands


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
            numeric_columns=(1, 2), visible_rows=2,
        )
        self.metrics_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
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
            layout.addWidget(EmptyStateWidget(
                title="Laporan uji belum tersedia",
                subtitle="Metrik akan ditampilkan setelah laporan model H+1 dapat dibaca.",
            ))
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
        layout.addStretch()
