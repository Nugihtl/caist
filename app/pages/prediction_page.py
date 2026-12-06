"""Show a historical H+1 score and the recorded outcome for the chosen district."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from app.widgets.empty_state import EmptyStateWidget
from app.widgets.section_header import SectionHeader
from app.widgets.status_badge import StatusBadge
from app.widgets.summary_card import SummaryCard
from src.database.ui_readers import load_daily_label, load_ui_snapshot
from src.ml.h1_demo import load_h1_demo


DAY = timedelta(days=1)
LABEL_DESCRIPTIONS = {
    "reported_event": "Banjir terlapor dalam data BNPB.",
    "pseudo_absence_hydro": "Hari kering yang dipakai sebagai pembanding proksi.",
    "unknown_no_report": "Belum diketahui karena tidak ada laporan yang dapat dipakai.",
}


class PredictionPage(QWidget):
    """Demonstrate the calendar-only baseline within its validation dates."""

    def __init__(self, parent=None, data_snapshot=None) -> None:
        super().__init__(parent)
        self.data_snapshot = data_snapshot if data_snapshot is not None else load_ui_snapshot()
        self.baseline = load_h1_demo()
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addWidget(SectionHeader(
            title="Prediksi H+1",
            description="Demo historis banjir terlapor dari regresi logistik kalender.",
        ))

        self.status_badge = StatusBadge(
            "Validasi historis tersedia" if self.baseline else "Laporan validasi belum tersedia",
            "available" if self.baseline else "unavailable",
        )
        layout.addWidget(self.status_badge, alignment=Qt.AlignmentFlag.AlignLeft)

        self.wilayah_combo = QComboBox()
        for region in self.data_snapshot.get("regions", []):
            self.wilayah_combo.addItem(
                f"{region['district_name']} - {region['parent_name']}", region["district_code"],
            )
        if not self.wilayah_combo.count():
            self.wilayah_combo.addItem("Data wilayah belum tersedia", None)

        self.tanggal_edit = QDateEdit()
        self.tanggal_edit.setDisplayFormat("dd/MM/yyyy")
        self.tanggal_edit.setCalendarPopup(True)
        self.tanggal_edit.setEnabled(self.baseline is not None)
        if self.baseline:
            first = self.baseline.first_target - DAY
            last = self.baseline.last_target - DAY
            self.tanggal_edit.setDateRange(
                QDate(first.year, first.month, first.day), QDate(last.year, last.month, last.day)
            )
            self.tanggal_edit.setDate(self.tanggal_edit.maximumDate())

        self.target_value = QLabel()
        self.btn_predict = QPushButton("Hitung skor H+1")
        self.btn_predict.setObjectName("primaryButton")
        self.btn_predict.setEnabled(self.baseline is not None)
        self.btn_predict.clicked.connect(self._show_result)
        form = QFrame()
        form.setObjectName("groupFrame")
        grid = QGridLayout(form)
        grid.setSpacing(12)
        grid.addWidget(QLabel("Kecamatan untuk riwayat"), 0, 0)
        grid.addWidget(self.wilayah_combo, 0, 1)
        grid.addWidget(QLabel("Tanggal acuan"), 1, 0)
        grid.addWidget(self.tanggal_edit, 1, 1)
        grid.addWidget(QLabel("Tanggal target H+1"), 2, 0)
        grid.addWidget(self.target_value, 2, 1)
        grid.addWidget(self.btn_predict, 3, 1)
        layout.addWidget(form)

        self.result_empty = EmptyStateWidget(
            title="Pilih tanggal untuk menghitung skor H+1",
            subtitle="Demo memakai tanggal target pada periode validasi 2023–2024.",
        )
        if self.baseline is None:
            self.result_empty.set_title("Laporan validasi tidak tersedia")
            self.result_empty.set_subtitle("Laporan baseline Stage 6B diperlukan untuk membuka demo.")
        layout.addWidget(self.result_empty)

        self.result = QFrame()
        self.result.setObjectName("groupFrame")
        result_layout = QVBoxLayout(self.result)
        self.score_card = SummaryCard(value="—", label="Skor kalender eksperimental · skala 0–1")
        result_layout.addWidget(self.score_card)
        self.history_value = QLabel()
        self.history_value.setWordWrap(True)
        result_layout.addWidget(self.history_value)
        note = QLabel(
            "Model memakai musim kalender. Skor pada tanggal yang sama berlaku seragam "
            "untuk semua kecamatan dan dinilai terhadap label proksi."
        )
        note.setWordWrap(True)
        result_layout.addWidget(note)
        layout.addWidget(self.result)
        layout.addStretch()

        self.tanggal_edit.dateChanged.connect(self._reset_result)
        self.wilayah_combo.currentIndexChanged.connect(self._reset_result)
        self._reset_result()

    def _target_date(self) -> date:
        return self.tanggal_edit.date().toPython() + DAY

    def _reset_result(self) -> None:
        self.target_value.setText(self._target_date().strftime("%d/%m/%Y") if self.baseline else "—")
        self.result.hide()
        self.result_empty.show()

    def _show_result(self) -> None:
        if self.baseline is None:
            return
        target = self._target_date()
        score = self.baseline.score(target)
        district = self.wilayah_combo.currentData()
        version = self.data_snapshot.get("data_version")
        label = load_daily_label(district, target, version) if district and version else None
        self.score_card.set_value(f"{score:.6f}")
        history = LABEL_DESCRIPTIONS.get(label, "Riwayat kecamatan untuk tanggal ini belum tersedia.")
        self.history_value.setText(f"Riwayat tanggal target · {history}")
        self.result_empty.hide()
        self.result.show()
