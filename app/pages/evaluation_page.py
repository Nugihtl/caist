"""Present the historical evaluation of the active combined H+1 model."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.widgets.data_table import DataTable, table_panel
from app.widgets.empty_state import EmptyStateWidget
from src.ml.h1_unified import load_model


class EvaluationPage(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 16)
        layout.setSpacing(10)
        self.metrics_table = DataTable(
            ["Model", "Persentil peringkat ↑", "Masuk 10 besar ↑"],
            numeric_columns=(1, 2), visible_rows=1,
        )
        try:
            evaluation = load_model()["evaluation"]
            test = evaluation["test"]
            metrics = test["scores"]["combined_h1"]
        except (OSError, KeyError, TypeError, ValueError):
            self.metrics_table.setParent(self)
            self.metrics_table.hide()
            layout.addWidget(EmptyStateWidget(
                title="Laporan uji belum tersedia",
                subtitle="Metrik akan ditampilkan setelah laporan model H+1 dapat dibaca.",
            ))
            layout.addStretch()
            return

        coverage = QLabel(
            f"Evaluasi 2026 · {test['dates']} tanggal · {test['village_days']} pasangan desa–tanggal terlapor"
        )
        coverage.setObjectName("pageDetail")
        coverage.setWordWrap(True)
        layout.addWidget(coverage)

        self.metrics_table.setRowCount(1)
        self.metrics_table.set_row(0, (
            "Gabungan H+1", f"{100 * metrics['mean_percentile']:.2f}", f"{100 * metrics['top_10_fraction']:.2f}%",
        ))
        layout.addWidget(table_panel(self.metrics_table))

        note = QLabel("Hasil ini memakai kembali tanggal uji 2026. Persentil menilai posisi desa terlapor dalam daftar.")
        note.setObjectName("pageDetail")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
