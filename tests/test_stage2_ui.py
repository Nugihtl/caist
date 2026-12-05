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
    assert window.windowTitle() == "CAIST — Prediksi Probabilitas Banjir Bandung Raya"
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


def test_empty_state_widgets_exist():
    window = MainWindow()
    assert window.page_monitoring.empty_state is not None
    assert window.page_prediction.result_empty is not None
    assert window.page_evaluation.cm_empty is not None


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
