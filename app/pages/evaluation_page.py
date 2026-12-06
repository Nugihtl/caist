"""Present validation metrics from the frozen H+1 calendar baseline."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.widgets.empty_state import EmptyStateWidget
from app.widgets.section_header import SectionHeader
from src.ml.h1_demo import load_h1_demo


class EvaluationPage(QWidget):
    """Compare the constant and seasonal models on the same historical sample."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        baseline = load_h1_demo()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addWidget(SectionHeader(
            title="Evaluasi H+1",
            description="Perbandingan baseline pada validasi historis banjir terlapor.",
        ))
        self.metrics_table = QTableWidget(0, 3, self)
        if baseline is None:
            self.metrics_table.hide()
            layout.addWidget(EmptyStateWidget(
                title="Laporan validasi tidak tersedia",
                subtitle="Metrik tampil setelah laporan eksperimen Stage 6B dapat dibaca.",
            ))
            return

        first = baseline.first_target.strftime("%d/%m/%Y")
        last = baseline.last_target.strftime("%d/%m/%Y")
        count = baseline.reported_events + baseline.dry_controls
        coverage = QLabel(
            f"Validasi {first}–{last} · {count:,} pasangan kecamatan–tanggal\n"
            f"{baseline.reported_events:,} banjir terlapor dan {baseline.dry_controls:,} hari kering pembanding"
        )
        coverage.setWordWrap(True)
        layout.addWidget(coverage)

        self.metrics_table.setHorizontalHeaderLabels(["Model", "Average precision ↑", "Brier score ↓"])
        self.metrics_table.setRowCount(2)
        self.metrics_table.setAlternatingRowColors(True)
        self.metrics_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.metrics_table.verticalHeader().hide()
        self.metrics_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for index, (name, metrics) in enumerate((
            ("Skor konstan", baseline.constant), ("Regresi logistik kalender", baseline.seasonal),
        )):
            for column, value in enumerate((name, f"{metrics.average_precision:.6f}", f"{metrics.brier_score:.6f}")):
                self.metrics_table.setItem(index, column, QTableWidgetItem(value))
        layout.addWidget(self.metrics_table, stretch=1)

        note = QLabel(
            f"{baseline.unknown_days:,} pasangan berstatus belum diketahui dikecualikan dari metrik. "
            "Angka di atas mengukur performa pada sampel proksi historis."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
