"""Acknowledge the CAIST development team and course lecturer."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QGridLayout, QLabel, QLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from app.widgets.credit_icons import credit_icon


CREDIT_TITLE = "Kredit Pengembangan CAIST"
CREDIT_DESCRIPTION = (
    "Apresiasi kepada tim pengembang dan dosen pengampu yang telah berkontribusi dalam pengembangan aplikasi CAIST."
)

_DEVELOPERS = (
    ("Dzaky Julian Putranto", "Fullstack Developer & QA", "qa"),
    ("Nugra Hasahatan Lubis", "Project Manager & Fullstack Developer", "project"),
    ("Muhammad Rizal Nurfuadi", "Fullstack Developer", "code"),
)


def _person_card(name: str, role: str, symbol: str, *, lecturer: bool = False) -> QFrame:
    card = QFrame()
    card.setObjectName("creditLecturer" if lecturer else "dataPanel")
    card.setSizePolicy(QSizePolicy.Policy.Expanding,
                       QSizePolicy.Policy.Maximum if lecturer else QSizePolicy.Policy.Preferred)
    direction = QBoxLayout.Direction.LeftToRight if lecturer else QBoxLayout.Direction.TopToBottom
    layout = QBoxLayout(direction, card)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    card.setMinimumHeight(104 if lecturer else 142)

    icon = QLabel()
    icon.setObjectName("creditLecturerIcon" if lecturer else "creditRoleIcon")
    icon.setFixedSize(38, 38)
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon.setPixmap(credit_icon(symbol, 22, "#d9f2ef" if lecturer else "#12675e"))
    layout.addWidget(icon, alignment=Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

    labels = QVBoxLayout()
    labels.setSpacing(4)
    for text, object_name in ((name, "creditName"), (role, "creditRole")):
        label = QLabel(text)
        label.setObjectName(object_name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        labels.addWidget(label)
    layout.addLayout(labels, stretch=1)
    layout.setAlignment(labels, Qt.AlignmentFlag.AlignVCenter)
    return card


class CreditPage(QWidget):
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
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        team_heading = QLabel("Tim Pengembang")
        team_heading.setObjectName("sectionTitle")
        layout.addWidget(team_heading)
        team = QWidget()
        team.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._team_layout = QGridLayout(team)
        self._team_layout.setContentsMargins(0, 0, 0, 0)
        self._team_layout.setSpacing(12)
        layout.addWidget(team)
        self._team = [_person_card(*person) for person in _DEVELOPERS]
        self._team_columns = 0
        self._arrange_team(1)

        layout.addSpacing(8)
        lecturer_heading = QLabel("Dosen Pengampu")
        lecturer_heading.setObjectName("sectionTitle")
        layout.addWidget(lecturer_heading)
        layout.addWidget(_person_card(
            "Muh. Asriadi AM, S.Pd., M.Pd.", "Dosen Pengampu Mata Kuliah", "lecturer", lecturer=True,
        ))
        layout.addStretch()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange_team(3 if event.size().width() >= 800 else 1)

    def _arrange_team(self, columns: int) -> None:
        if columns == self._team_columns:
            return
        self._team_columns = columns
        compact = columns == 1
        direction = QBoxLayout.Direction.LeftToRight if compact else QBoxLayout.Direction.TopToBottom
        for index, card in enumerate(self._team):
            self._team_layout.removeWidget(card)
            card.layout().setDirection(direction)
            card.setMinimumHeight(88 if compact else 142)
            self._team_layout.addWidget(card, index // columns, index % columns)
            self._team_layout.setColumnStretch(index, int(index < columns))
