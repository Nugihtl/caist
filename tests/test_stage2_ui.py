"""Smoke test untuk Stage 2 Desktop UI Foundation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication.instance() or QApplication([])  # noqa: E402

from app import main_window  # noqa: E402
from app.main_window import MainWindow  # noqa: E402
from app.pages.dashboard_page import DashboardPage  # noqa: E402
from app.pages.evaluation_page import EvaluationPage  # noqa: E402
from app.pages.monitoring_page import MonitoringPage  # noqa: E402
from app.pages.prediction_page import PredictionPage  # noqa: E402
from app.pages.region_page import RegionPage  # noqa: E402
from app.widgets.empty_state import EmptyStateWidget  # noqa: E402
from app.widgets.header import HeaderWidget  # noqa: E402
from app.widgets import leaflet_map  # noqa: E402
from app.widgets.map_placeholder import MapPlaceholderWidget  # noqa: E402
from app.widgets.sidebar import SidebarWidget  # noqa: E402


def test_mainwindow_initialization():
    window = MainWindow()
    assert window is not None
    assert window.windowTitle() == "CAIST — Monitoring dan Eksperimen Banjir H+1"
    assert "#centralPanel" in window.styleSheet()


def test_all_pages_created():
    window = MainWindow()
    assert window.page_dashboard is not None
    assert window.page_monitoring is not None
    assert window.page_prediction is not None
    assert window.page_region is not None
    assert window.page_evaluation is not None


def test_stacked_widget_has_5_pages():
    window = MainWindow()
    assert window.stack.count() == 5


def test_sidebar_navigation_changes_page():
    window = MainWindow()
    # Default: Dashboard
    assert window.stack.currentWidget() is window.page_dashboard

    # Pindah ke Monitoring
    window.sidebar.pageChanged.emit("monitoring")
    assert window.stack.currentWidget() is window.page_monitoring

    # Pindah ke Prediksi
    window.sidebar.pageChanged.emit("prediction")
    assert window.stack.currentWidget() is window.page_prediction

    # Pindah ke Data Wilayah
    window.sidebar.pageChanged.emit("region")
    assert window.stack.currentWidget() is window.page_region

    # Pindah ke Evaluasi
    window.sidebar.pageChanged.emit("evaluation")
    assert window.stack.currentWidget() is window.page_evaluation

    # Kembali ke Dashboard
    window.sidebar.pageChanged.emit("dashboard")
    assert window.stack.currentWidget() is window.page_dashboard


def test_header_updates_with_page():
    window = MainWindow()
    window.sidebar.pageChanged.emit("monitoring")
    assert "Monitoring" in window.header.title_label.text()

    window.sidebar.pageChanged.emit("prediction")
    assert "Prediksi" in window.header.title_label.text()

    window.sidebar.pageChanged.emit("dashboard")
    assert "Dashboard" in window.header.title_label.text()


def test_dashboard_map_uses_full_width_and_keeps_summaries_below(monkeypatch, tmp_path):
    # Test Qt layout deterministically without data files or internet tiles.
    snapshot = {
        "connected": True,
        "data_version": "test",
        "regions": [],
        "history": {"district_days": 3, "source_rows": 4},
        "daily": {"rows": 12, "date_start": "2022-01-01", "date_end": "2022-01-12"},
    }
    monkeypatch.setattr(main_window, "load_ui_snapshot", lambda: snapshot)
    monkeypatch.setattr(leaflet_map, "load_map_payload", dict)
    monkeypatch.setattr(leaflet_map, "MAP_FILE", tmp_path / "missing-map.html")
    window = MainWindow()
    window.show()
    try:
        page = window.page_dashboard
        view = page.map_widget.view
        page.map_widget.bridge.reportStatus("Resource peta tidak ditemukan: " + "x" * 160)
        content_layout = page.content.layout()
        assert [content_layout.itemAt(index).widget() for index in range(4)] == [
            page.kpi_row, page.map_section, page.risk_section, page.monitoring_section,
        ]
        assert [label.text() for label in page.kpi_row.findChildren(QLabel, "dashboardKpiValue")] == [
            "0", "3", "4",
        ]
        assert page.kpi_row.findChild(QLabel, "dashboardKpiDate").text() == "2022-01-01 – 2022-01-12"
        assert "SQLite terhubung" in window.header.status_label.text()

        for width, height, map_height in ((1200, 800, 480), (1024, 700, 420), (1440, 900, 480)):
            window.resize(width, height)
            app.processEvents()
            margins = content_layout.contentsMargins()
            assert view.isVisible()
            assert view.height() >= map_height
            assert view.width() == page.kpi_row.width()
            assert view.width() == page.scroll_area.viewport().width() - margins.left() - margins.right()
            assert page.scroll_area.horizontalScrollBar().maximum() == 0

        window.resize(1024, 700)
        app.processEvents()
        menu = window.sidebar.menu
        assert menu.visualItemRect(menu.item(menu.count() - 1)).bottom() < menu.viewport().height()
        scroller = page.scroll_area.verticalScrollBar()
        assert scroller.maximum() > 0
        scroller.setValue(scroller.maximum())
        assert page.monitoring_section.geometry().bottom() - scroller.value() < page.scroll_area.viewport().height()
    finally:
        window.close()


def test_disconnected_dashboard_does_not_show_numeric_kpis(monkeypatch):
    monkeypatch.setattr(leaflet_map, "load_map_payload", dict)
    page = DashboardPage(data_snapshot={"connected": False})
    assert {label.text() for label in page.kpi_row.findChildren(QLabel, "dashboardKpiValue")} == {"—"}
    assert page.kpi_row.findChild(QLabel, "dashboardKpiDate").text() == "—"
    assert "belum tersedia" in page.monitoring_section.findChild(QLabel, "dashboardSummaryText").text()


def test_monitoring_initial_state_and_h1_pages():
    window = MainWindow()
    assert window.page_monitoring.empty_state is not None
    assert window.page_prediction.btn_predict.isEnabled()
    assert window.page_prediction.result.isHidden()
    table = window.page_evaluation.metrics_table
    assert table.rowCount() == 2
    assert table.item(1, 1).text() == "0.044451"
    window.close()


def test_light_content_colors_under_dark_system_palette():
    from PySide6.QtGui import QColor, QPalette

    previous_palette = app.palette()
    previous_style = app.style().name()
    dark = QPalette(QColor("#282828"), QColor("#282828"))
    role = QPalette.ColorRole
    for color_role in (role.Text, role.WindowText, role.ButtonText):
        dark.setColor(color_role, QColor("#ffffff"))
    app.setPalette(dark)
    try:
        main_window.configure_theme(app)
        window = MainWindow()
        window.ensurePolished()
        prediction = window.page_prediction
        for widget in (prediction.target_value, prediction.history_value):
            assert widget.palette().color(role.WindowText).lightness() < 100
        for widget in (
            prediction.tanggal_edit, prediction.tanggal_edit.calendarWidget(),
            prediction.wilayah_combo, prediction.wilayah_combo.view(),
            window.page_region.table, window.page_evaluation.metrics_table,
        ):
            assert widget.palette().color(role.Text).lightness() < 100
            assert widget.palette().color(role.Base).lightness() > 220
        assert window.page_monitoring.station_tab.palette().color(role.Window).lightness() > 220
        window.close()
    finally:
        app.setStyle(previous_style)
        app.setPalette(previous_palette)


def test_h1_demo_updates_history_and_keeps_same_day_score(monkeypatch):
    from datetime import date

    from PySide6.QtCore import QDate

    from app.pages import prediction_page

    calls = []

    def daily_label(code, target, version):
        calls.append((code, target, version))
        return "reported_event" if code == "32.04.12" else "unknown_no_report"

    monkeypatch.setattr(prediction_page, "load_daily_label", daily_label)
    page = PredictionPage(data_snapshot={
        "data_version": "test",
        "regions": [
            {"district_code": "32.04.12", "district_name": "Dayeuhkolot", "parent_name": "Bandung"},
            {"district_code": "32.04.05", "district_name": "Cileunyi", "parent_name": "Bandung"},
        ],
    })
    page.tanggal_edit.setDate(QDate(2024, 1, 31))
    page.btn_predict.click()
    assert page.target_value.text() == "01/02/2024"
    assert page.history_value.text().endswith("Banjir terlapor dalam data BNPB.")
    assert calls == [("32.04.12", date(2024, 2, 1), "test")]
    score = page.score_card.value_label.text()
    page.wilayah_combo.setCurrentIndex(1)
    assert page.result.isHidden()
    page.btn_predict.click()
    assert page.history_value.text().endswith("tidak ada laporan yang dapat dipakai.")
    assert page.score_card.value_label.text() == score
    page.close()


def test_h1_pages_can_open_without_the_frozen_report(monkeypatch, tmp_path):
    from src.ml import h1_demo

    monkeypatch.setattr(h1_demo, "REPORT_PATH", tmp_path / "missing.json")
    prediction = PredictionPage(data_snapshot={})
    evaluation = EvaluationPage()
    assert not prediction.btn_predict.isEnabled()
    assert evaluation.metrics_table.rowCount() == 0
    prediction.close()
    evaluation.close()


def test_widgets_instantiable():
    sidebar = SidebarWidget()
    assert sidebar is not None
    assert sidebar.menu.count() == 5

    header = HeaderWidget()
    assert header is not None

    map_ph = MapPlaceholderWidget()
    assert map_ph is not None

    empty = EmptyStateWidget()
    assert empty is not None
