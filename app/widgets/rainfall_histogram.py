"""Show the distribution of paired ECMWF and CHIRPS rainfall errors."""

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
import numpy as np
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout


class RainfallHistogram(QFrame):
    def __init__(self, leads: tuple[int, ...], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dataPanel")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 12, 16, 12)
        self._layout.setSpacing(8)

        title = QLabel("Histogram galat hujan")
        title.setObjectName("sectionTitle")
        self._layout.addWidget(title)

        controls = QHBoxLayout()
        lead_label = QLabel("&Lead prakiraan")
        lead_label.setObjectName("dataFieldLabel")
        self.lead_picker = QComboBox()
        for lead in leads:
            self.lead_picker.addItem(f"{lead}–{lead + 24} jam", lead)
        self.lead_picker.setEnabled(False)
        self.lead_picker.currentIndexChanged.connect(self._draw)
        lead_label.setBuddy(self.lead_picker)
        controls.addWidget(lead_label)
        controls.addWidget(self.lead_picker)
        controls.addStretch()
        self._layout.addLayout(controls)

        self.status = QLabel("Pasangan historis belum tersedia untuk histogram.")
        self.status.setObjectName("pageDetail")
        self.status.setWordWrap(True)
        self._layout.addWidget(self.status)

        self.canvas = None
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.timeout.connect(lambda: self.setStyleSheet(""))

    def set_errors(self, errors_by_lead: dict[int, np.ndarray]) -> None:
        all_errors = np.concatenate(list(errors_by_lead.values()))
        self._edges = MaxNLocator(nbins=22).tick_values(min(-5, all_errors.min()), max(5, all_errors.max()))
        self._counts = {lead: np.histogram(errors, bins=self._edges)[0] for lead, errors in errors_by_lead.items()}
        self._max_count = max(counts.max() for counts in self._counts.values())
        if self.canvas is None:
            figure = Figure(layout="constrained", facecolor="#ffffff")
            self.axes = figure.add_subplot()
            self.canvas = FigureCanvasQTAgg(figure)
            self.canvas.setAccessibleName("Distribusi galat hujan ECMWF terhadap CHIRPS")
            self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.canvas.setMinimumWidth(0)
            self.canvas.setFixedHeight(300)
            self._layout.addWidget(self.canvas)
        self.lead_picker.setEnabled(True)
        self._draw()

    def _draw(self) -> None:
        if self.canvas is None:
            return
        counts = self._counts[self.lead_picker.currentData()]
        axes = self.axes
        axes.clear()
        axes.set_axisbelow(True)
        axes.grid(axis="y", color="#e2e8f0")
        axes.bar(self._edges[:-1], counts, width=np.diff(self._edges), align="edge",
                 color="#137569", edgecolor="#ffffff", linewidth=0.7)
        axes.axvline(0, color="#1e3a5f", linestyle="--", linewidth=1.5)
        axes.set(xlim=(self._edges[0], self._edges[-1]), ylim=(0, self._max_count * 1.12),
                 xlabel="Galat hujan (ECMWF − CHIRPS, mm/24 jam)", ylabel="Jumlah pasangan")
        axes.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
        axes.xaxis.set_major_locator(MaxNLocator(nbins=8))
        axes.spines[["top", "right"]].set_visible(False)
        total = int(counts.sum())
        if total:
            self.status.setText(f"{total} pasangan kecamatan–hari. Kiri dari 0 mm berarti ECMWF lebih kering, "
                                "kanan berarti lebih basah daripada CHIRPS.")
        else:
            self.status.setText("Lead ini belum memiliki pasangan kecamatan–hari yang lengkap.")
        self.canvas.draw_idle()

    def highlight(self) -> None:
        self.setStyleSheet("QFrame#dataPanel { border-color: #137569; }")
        if self.lead_picker.isEnabled():
            self.lead_picker.setFocus(Qt.FocusReason.OtherFocusReason)
        self._highlight_timer.start(4000)
