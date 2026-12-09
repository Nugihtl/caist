"""Smoke test untuk Stage 2 Desktop UI Foundation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStatusBar  # noqa: E402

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
    assert window.page_statistics is not None
    assert window.page_credit is not None


def test_stacked_widget_has_7_pages():
    window = MainWindow()
    assert window.stack.count() == 7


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

    # Pindah ke Sumber Data
    window.sidebar.pageChanged.emit("region")
    assert window.stack.currentWidget() is window.page_region

    # Pindah ke Evaluasi
    window.sidebar.pageChanged.emit("evaluation")
    assert window.stack.currentWidget() is window.page_evaluation

    # Kembali ke Dashboard
    window.sidebar.pageChanged.emit("dashboard")
    assert window.stack.currentWidget() is window.page_dashboard


def test_header_is_hidden_on_dashboard_and_updates_on_other_pages():
    window = MainWindow()
    assert window.header.isHidden()
    assert not window.header.title_label.text()
    assert not window.header.subtitle_label.text()
    menu = window.sidebar.menu
    assert [menu.item(row).text() for row in range(menu.count())] == [
        "Dashboard", "Monitoring", "Prediksi H+1", "Sumber Data", "Evaluasi Model", "Materi Statistik", "Kredit",
    ]

    map_title = window.page_dashboard.findChild(QLabel, "dashboardMapTitle")
    map_title.ensurePolished()
    assert map_title.font().pixelSize() == 20
    for page_key, title in (
        ("monitoring", "Monitoring"),
        ("prediction", "Prediksi H+1"),
        ("region", "Sumber Data"),
        ("evaluation", "Evaluasi Model"),
        ("statistics", "Materi Statistik"),
        ("credit", "Kredit Pengembangan CAIST"),
    ):
        window.sidebar.pageChanged.emit(page_key)
        assert not window.header.isHidden()
        assert window.header.title_label.text() == title
        window.header.title_label.ensurePolished()
        assert window.header.title_label.font().pixelSize() == map_title.font().pixelSize()
        if page_key == "prediction":
            description = window.header.subtitle_label.text()
            for term in ("ECMWF", "BNPB", "DEMNAS", "ESA WorldCover", "debit", "BBWS", "jika keduanya tersedia"):
                assert term in description
        if page_key == "region":
            assert window.header.subtitle_label.text() == (
                "Ketersediaan, cakupan, dan integrasi sumber data CAIST untuk Bandung Raya"
            )

    window.sidebar.pageChanged.emit("dashboard")
    assert window.header.isHidden()
    assert not window.header.title_label.text()
    assert not window.header.subtitle_label.text()


def test_credit_menu_opens_exact_credits_and_reflows_on_resize(monkeypatch, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFrame

    monkeypatch.setattr(leaflet_map, "load_map_payload", dict)
    monkeypatch.setattr(leaflet_map, "MAP_FILE", tmp_path / "missing-map.html")
    window = MainWindow()
    window.resize(1280, 800)
    window.show()
    try:
        app.processEvents()
        menu = window.sidebar.menu
        credit_item = menu.item(menu.count() - 1)
        assert credit_item.text() == "Kredit"
        assert menu.item(menu.count() - 2).text() == "Materi Statistik"
        assert not credit_item.icon().isNull()
        QTest.mouseClick(menu.viewport(), Qt.MouseButton.LeftButton, pos=menu.visualItemRect(credit_item).center())
        app.processEvents()

        page = window.page_credit
        assert window.stack.currentWidget() is page
        assert credit_item.isSelected()
        assert window.header.title_label.text() == "Kredit Pengembangan CAIST"
        assert window.header.subtitle_label.text() == (
            "Apresiasi kepada tim pengembang dan dosen pengampu yang telah berkontribusi dalam pengembangan aplikasi CAIST."
        )
        people = page.findChildren(QFrame, "dataPanel") + page.findChildren(QFrame, "creditLecturer")
        assert [(card.findChild(QLabel, "creditName").text(), card.findChild(QLabel, "creditRole").text())
                for card in people] == [
            ("Dzaky Julian Putranto", "Fullstack Developer & QA"),
            ("Nugra Hasahatan Lubis", "Project Manager & Fullstack Developer"),
            ("Muhammad Rizal Nurfuadi", "Fullstack Developer"),
            ("Muh. Asriadi AM, S.Pd., M.Pd.", "Dosen Pengampu Mata Kuliah"),
        ]
        developers, lecturer = people[:3], people[3]
        assert len({card.y() for card in developers}) == 1
        assert len({card.height() for card in developers}) == 1
        assert developers[0].x() < developers[1].x() < developers[2].x()

        window.resize(1024, 700)
        app.processEvents()
        assert len({card.x() for card in developers}) == 1
        assert developers[0].y() < developers[1].y() < developers[2].y()
        assert page.scroll_area.horizontalScrollBar().maximum() == 0
        page.scroll_area.ensureWidgetVisible(lecturer)
        viewport = page.scroll_area.viewport()
        assert viewport.rect().contains(lecturer.mapTo(viewport, lecturer.rect().bottomRight()))

        window.sidebar.set_active_page("statistics")
        assert window.stack.currentWidget() is window.page_statistics
        window.sidebar.set_active_page("credit")
        assert window.stack.currentWidget() is page
        assert credit_item.isSelected()
    finally:
        window.close()


def test_statistics_links_open_and_highlight_the_implementation(monkeypatch, tmp_path):
    from app.pages import evaluation_page

    monkeypatch.setattr(leaflet_map, "load_map_payload", dict)
    monkeypatch.setattr(leaflet_map, "MAP_FILE", tmp_path / "missing-map.html")
    monkeypatch.setattr(DashboardPage, "request_h1", lambda *args, **kwargs: None)
    monkeypatch.setattr(evaluation_page, "_rainfall_evaluation", lambda: (
        {
            lead: [dict(weighted_mm=x, chirps_mm=y, climatology_mm=2, event_group=str(index))
                   for index, (x, y) in enumerate(pairs)]
            for lead, pairs in {0: [(0, 1), (1, 0), (2, 2)], 24: [(1, 9)], 48: []}.items()
        },
        ["2024-01-01", "2024-12-31"],
    ))
    window = MainWindow()
    window.resize(1024, 700)
    window.sidebar.set_active_page("statistics")
    window.show()
    try:
        app.processEvents()
        lessons = window.page_statistics
        evaluation = window.page_evaluation
        prediction = window.page_prediction
        assert lessons.scroll_area.horizontalScrollBar().maximum() == 0
        for topic, page, table, highlighted in (
            ("ranking", evaluation, evaluation.metrics_table, (0, 1, 2)),
            ("category", prediction, prediction.table, (3,)),
            ("pearson", evaluation, evaluation.rainfall_table, (2,)),
            ("spearman", evaluation, evaluation.rainfall_table, (3,)),
            ("kendall", evaluation, evaluation.rainfall_table, (4,)),
            ("wilcoxon", evaluation, evaluation.wilcoxon_table, (0, 1, 2, 3, 4, 5)),
        ):
            window.sidebar.set_active_page("statistics")
            assert window.stack.currentWidget() is lessons
            assert window.sidebar.menu.currentItem().text() == "Materi Statistik"
            button = lessons.findChild(QPushButton, f"statisticsLink_{topic}")
            lessons.scroll_area.ensureWidgetVisible(button)
            button.click()
            app.processEvents()
            assert window.stack.currentWidget() is page
            assert table.isVisible()
            assert tuple(table.horizontalHeader().highlighted_sections) == highlighted
            if page is evaluation:
                viewport = evaluation.scroll_area.viewport()
                assert viewport.rect().contains(table.mapTo(viewport, table.rect().bottomRight()))
            else:
                assert not table.currentIndex().isValid()

        window.sidebar.set_active_page("statistics")
        button = lessons.findChild(QPushButton, "statisticsLink_histogram")
        lessons.scroll_area.ensureWidgetVisible(button)
        button.click()
        app.processEvents()
        assert window.stack.currentWidget() is evaluation
        histogram = evaluation.rainfall_histogram
        viewport = evaluation.scroll_area.viewport()
        assert viewport.rect().contains(histogram.mapTo(viewport, histogram.rect().topLeft()))
        assert viewport.rect().contains(histogram.mapTo(viewport, histogram.rect().bottomRight()))
        assert histogram.lead_picker.hasFocus()
        x_limits = histogram.axes.get_xlim()
        y_limits = histogram.axes.get_ylim()
        assert sum(bar.get_height() for bar in histogram.axes.patches) == 3
        assert sum(bar.get_height() for bar in histogram.axes.patches if bar.get_x() < 0) == 1
        histogram.lead_picker.setCurrentIndex(1)
        assert histogram.axes.get_xlim() == x_limits and histogram.axes.get_ylim() == y_limits
        assert sum(bar.get_height() for bar in histogram.axes.patches if bar.get_x() < 0) == 1
        assert sum(bar.get_height() for bar in histogram.axes.patches) == 1
        histogram.lead_picker.setCurrentIndex(2)
        assert "belum memiliki pasangan" in histogram.status.text()
        wilcoxon = evaluation.wilcoxon_table
        assert [wilcoxon.item(0, col).text() for col in range(wilcoxon.columnCount())] == [
            "0–24 jam", "3", "3", "0.00", "0", "1",
        ]
    finally:
        window.close()


def test_dashboard_map_uses_full_width_and_has_controls_above_it(monkeypatch, tmp_path):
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
        assert content_layout.count() == 1
        assert content_layout.itemAt(0).widget() is page.map_section
        assert [label.text() for label in page.kpi_row.findChildren(QLabel, "dashboardKpiLabel")] == [
            "Indeks banjir sangat tinggi", "Indeks banjir rendah", "Prakiraan cuaca Bandung Raya",
            "Data prakiraan diambil",
        ]
        assert [label.text() for label in page.kpi_row.findChildren(QLabel, "dashboardKpiValue")] == [
            "—", "—", "—", "—",
        ]
        assert page.retrieved_time.isHidden()
        assert all(label.text() != "Peringkat relatif" for label in page.kpi_row.findChildren(QLabel))
        assert page.map_section.findChild(QLabel, "dashboardMapTitle").text() == "Peta Bandung Raya"
        assert page.village_search.placeholderText() == "Cari kelurahan/desa"
        assert page.reload_button.text() == "Muat ulang data"
        assert window.header.findChild(QLabel, "headerStatus") is None
        assert window.stack.geometry().top() == window.centralWidget().contentsRect().top()
        assert window.findChild(QStatusBar) is None
        region_table = window.page_region.table
        assert [region_table.item(0, column).text() for column in range(4)] == [
            "Database lokal (SQLite)", "Terhubung", "Ringkasan data", "0 kecamatan · versi test",
        ]

        for width, height, map_height in ((1200, 800, 480), (1024, 700, 420), (1440, 900, 480)):
            window.resize(width, height)
            app.processEvents()
            margins = content_layout.contentsMargins()
            assert view.isVisible()
            assert view.height() >= map_height
            assert view.width() == page.kpi_row.width()
            assert view.width() == page.scroll_area.viewport().width() - margins.left() - margins.right()
            assert page.scroll_area.horizontalScrollBar().maximum() == 0
            for control in (page.village_search, page.search_button, page.reload_button):
                assert page.forecast_heading.geometry().bottom() < control.geometry().top()
                assert control.geometry().bottom() < page.kpi_row.geometry().top()
            assert page.kpi_row.geometry().bottom() < page.map_widget.geometry().top()

        window.resize(1024, 700)
        app.processEvents()
        menu = window.sidebar.menu
        assert menu.visualItemRect(menu.item(menu.count() - 1)).bottom() < menu.viewport().height()
        scroller = page.scroll_area.verticalScrollBar()
        scroller.setValue(scroller.maximum())
        assert page.map_section.geometry().bottom() - scroller.value() < page.scroll_area.viewport().height()
    finally:
        window.close()


def test_dashboard_without_geography_and_data_sources_without_database(monkeypatch):
    monkeypatch.setattr(leaflet_map, "load_map_payload", dict)
    page = DashboardPage()
    assert not page.reload_button.isEnabled()
    region = RegionPage(data_snapshot={"connected": False, "error": "Data uji belum tersedia"})
    assert [region.table.item(0, column).text() for column in range(4)] == [
        "Database lokal (SQLite)", "Belum tersedia", "Ringkasan data", "Data uji belum tersedia",
    ]
    assert "Prakiraan cuaca BMKG" in {region.table.item(row, 0).text() for row in range(region.table.rowCount())}
    region.close()


def test_manual_reload_updates_prediction_and_source_inventory(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace

    from app.pages import dashboard_page, region_page
    from app.widgets import archive_refresh

    app = QApplication.instance() or QApplication([])
    pool = SimpleNamespace(start=lambda job: job.run())
    for module in (dashboard_page, archive_refresh):
        monkeypatch.setattr(module, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    now = datetime(2026, 12, 9, 9, tzinfo=dashboard_page.JAKARTA)
    monkeypatch.setattr(dashboard_page, "datetime", SimpleNamespace(now=lambda zone: now, strptime=datetime.strptime))
    monkeypatch.setattr(dashboard_page, "load_village_weather", lambda now: {})
    calls = []
    rain_available = False
    fail_ecmwf = True

    def collect_rain(root):
        nonlocal rain_available
        calls.append("ECMWF")
        if fail_ecmwf:
            raise ConnectionError("ECMWF fixture unavailable")
        rain_available = True

    def collect_river(root, target, gauges, as_of):
        calls.append("FFWS")
        assert target == "2026-12-10"

    def source_status():
        return {"ecmwf_h1": ("Tersedia", "1 wilayah")} if rain_available else {}

    monkeypatch.setattr(dashboard_page, "refresh_live_archive", collect_rain)
    monkeypatch.setattr(dashboard_page.ffws, "collect_live", collect_river)
    monkeypatch.setattr(region_page, "load_source_status", source_status)
    window = MainWindow()
    codes = window.page_dashboard.map_widget.village_codes
    code = next(iter(codes))
    monkeypatch.setattr(dashboard_page, "load_model", lambda: {"villages": dict.fromkeys(codes), "gauges": {code: {}}})
    monkeypatch.setattr(dashboard_page, "read_h1", lambda *args: {
        "target": "10/12/2026", "scope": len(codes), "river_count": 0, "river_scope": 1,
        "rankings": {code: {"rank": 1, "rain_mm": 20, "river": None}} if rain_available else {},
    })

    try:
        window.sidebar.set_active_page("region")
        window.show()
        app.processEvents()
        region, prediction = window.page_region, window.page_prediction
        rain_row = region._archive_rows["ecmwf_h1"]
        assert calls == []

        region.reload_button.click()
        assert calls == ["ECMWF", "FFWS"]
        assert prediction.table.model().rowCount() == 0
        assert "Pembaruan ECMWF gagal." in region.table.item(rain_row, 3).text()

        fail_ecmwf = False
        region.reload_button.click()
        assert calls == ["ECMWF", "FFWS"] * 2
        assert prediction.table.model().rowCount() == 1
        assert [region.table.item(rain_row, col).text() for col in (1, 3)] == ["Tersedia", "1 wilayah"]

        window.sidebar.set_active_page("prediction")
        prediction.reload_button.click()
        assert calls == ["ECMWF", "FFWS"] * 3
        assert prediction.table.model().rowCount() == 1
    finally:
        window.close()


def test_monitoring_initial_state_and_h1_pages():
    from app.widgets.summary_card import SummaryCard

    window = MainWindow()
    assert window.page_monitoring.empty_state is not None
    assert window.page_prediction.reload_button.isEnabled()
    assert window.page_prediction.table.model().rowCount() == 0
    evaluation = window.page_evaluation
    assert {card.label_label.text(): card.value_label.text() for card in evaluation.findChildren(SummaryCard)} == {
        "Tanggal uji": "10", "Pasangan desa–tanggal terlapor": "22",
        "Kelompok kejadian": "9", "Wilayah pembanding per tanggal": "611",
    }
    table = evaluation.metrics_table
    assert [[table.item(row, column).text() for column in range(3)] for row in range(table.rowCount())] == [
        ["Gabungan H+1", "89.53", "46.53%"],
        ["Riwayat BNPB saja", "85.86", "46.53%"],
    ]
    dates = evaluation.dates_table
    assert dates.rowCount() == 11
    assert [dates.item(0, column).text() for column in range(6)] == ["18/01/2026", "2", "1", "0", "0", "1"]
    assert [dates.item(10, column).text() for column in range(6)] == ["Total", "22", "6", "5", "4", "7"]
    window.close()


def test_data_pages_fit_their_tables_at_minimum_window_width(monkeypatch):
    from datetime import datetime, timedelta
    from pathlib import Path
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from app.pages import region_page
    from app.widgets import archive_refresh, bmkg_forecast, ecmwf_rainfall
    from src.data.bmkg.weather import WIB

    start = datetime(2026, 12, 8, tzinfo=WIB)
    code = "32.73.05"
    monkeypatch.setattr(bmkg_forecast, "load_latest_weather", lambda: {
        "quality": {"accepted_adm4": 1, "requested_adm4": 1},
        "districts": {code: {
            "cycle": start, "expected": 1, "rows": [{
                "valid_utc": start.isoformat(), "t_mean": "23", "hu_mean": "90",
                "ws_mean": "3", "returned_villages": 1,
            }],
        }},
    })
    monkeypatch.setattr(ecmwf_rainfall, "load_latest_rainfall", lambda: {
        "retrieved_at": start,
        "districts": {code: {
            "name": "Andir",
            "periods": [
                {
                    "start": start + timedelta(days=day), "end": start + timedelta(days=day + 1),
                    "rainfall_mm": day + 1,
                }
                for day in range(3)
            ],
        }},
    })
    monkeypatch.setattr(region_page, "load_source_status", lambda: {
        "ecmwf": ("Tersedia", "80 kecamatan · 72 jam · Diambil 08/12/2026 08.00 WIB."),
        "ecmwf_h1": ("Sebagian tersedia", "600/611 desa dan kelurahan untuk 09/12/2026."),
        "bmkg": ("Arsip kedaluwarsa", "611/611 desa dan kelurahan pada arsip terakhir."),
    })
    pool = SimpleNamespace(start=lambda job: job.run())
    monkeypatch.setattr(archive_refresh, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    monkeypatch.setattr(DashboardPage, "request_h1", lambda *args, **kwargs: None)

    previous_palette = app.palette()
    previous_style = app.style().name()
    # The offscreen Windows platform cannot discover the normal desktop fonts.
    font_ids = []
    if os.name == "nt":
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf"):
            font_id = QFontDatabase.addApplicationFont(str(fonts / name))
            if font_id >= 0:
                font_ids.append(font_id)
    main_window.configure_theme(app)
    window = MainWindow()
    window.resize(1024, 700)
    monitoring = window.page_monitoring
    monitoring._station_requested = True
    prediction = window.page_prediction
    village_code = next(iter(prediction.village_labels))
    prediction.show_prediction(
        {"rankings": {village_code: {"rank": 1, "rain_mm": 3, "river": None}}},
        "Prakiraan H+1",
    )
    window.show()
    try:
        for page, widget, table, numeric_column in (
            ("monitoring", monitoring.forecast, monitoring.forecast.table, 1),
            ("monitoring", monitoring.rainfall, monitoring.rainfall.table, 2),
            ("prediction", window.page_prediction, window.page_prediction.table, 4),
            ("region", window.page_region, window.page_region.table, None),
            ("evaluation", window.page_evaluation, window.page_evaluation.metrics_table, 1),
        ):
            window.sidebar.pageChanged.emit(page)
            if page == "monitoring":
                monitoring.tabs.setCurrentWidget(widget)
                assert widget.findChild(QPushButton, "dataReload").text() == "Muat ulang data"
                assert widget.district.width() <= 320
            QTest.qWait(100)

            if page == "prediction":
                description = window.header.subtitle_label
                assert description.height() >= description.heightForWidth(description.width())
            assert table.parentWidget().objectName() == "dataPanel"
            assert table.isVisible()
            assert not table.verticalHeader().isVisible()
            widths = (table.horizontalHeader().length(), table.viewport().width())
            assert table.horizontalScrollBar().maximum() == 0, (page, widths)
            assert widths[0] == widths[1], (page, widths)
            model = table.model()
            if numeric_column is not None and model.rowCount():
                alignment = model.index(0, numeric_column).data(Qt.ItemDataRole.TextAlignmentRole)
                assert alignment & Qt.AlignmentFlag.AlignRight
            if widget is monitoring.rainfall or page == "evaluation":
                assert table.verticalScrollBar().maximum() == 0
                assert table.height() < widget.height()
            if page == "evaluation":
                assert widget.scroll_area.horizontalScrollBar().maximum() == 0
                dates = widget.dates_table
                assert dates.horizontalScrollBar().maximum() == 0
                assert dates.verticalScrollBar().maximum() == 0
            if page == "region":
                rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
                assert table.item(rows["Prakiraan hujan ECMWF 72 jam"], 1).text() == "Tersedia"
                assert table.item(rows["Prakiraan hujan ECMWF H+1"], 1).text() == "Sebagian tersedia"
                assert table.item(rows["Prakiraan hujan ECMWF H+1"], 2).text() == "Dashboard, Prediksi H+1"
                assert table.item(rows["Prakiraan cuaca BMKG"], 1).text() == "Arsip kedaluwarsa"
                table.scrollToBottom()
                assert table.visualItemRect(table.item(table.rowCount() - 1, 0)).isValid()
        assert monitoring.rainfall.table.rowCount() == 3
        assert monitoring.rainfall.table.item(2, 2).text() == "3.0"
        assert window.page_region.findChild(QLabel, "sectionTitle") is None
    finally:
        window.close()
        app.setStyle(previous_style)
        app.setPalette(previous_palette)
        for font_id in font_ids:
            QFontDatabase.removeApplicationFont(font_id)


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
        assert prediction.status.palette().color(role.WindowText).lightness() < 100
        for widget in (prediction.table, window.page_region.table, window.page_evaluation.metrics_table):
            assert widget.palette().color(role.Text).lightness() < 100
            assert widget.palette().color(role.Base).lightness() > 220
        assert window.page_monitoring.station_tab.palette().color(role.Window).lightness() > 220
        window.close()
    finally:
        app.setStyle(previous_style)
        app.setPalette(previous_palette)


def test_prediction_table_shows_the_same_forecast_sent_to_the_map():
    import json

    window = MainWindow()
    dashboard = window.page_dashboard
    villages = dashboard.map_widget.village_labels
    first, second, third = sorted(villages)[:3]
    common = {"elevation_p10_m": 660, "built_up_share": 0.2, "report_days": 2}
    h1 = {
        "target": "08/12/2026",
        "retrieved": "07/12/2026 20:00 WIB",
        "score_thresholds": [1.0, 2.0, 3.0],
        "rankings": {
            first: common | {"rank": 2, "score": 0.5, "rain_mm": 10, "river": None},
            second: common | {"rank": 1, "score": 3.5, "rain_mm": 20, "river": {"water_level_m": 5.5, "discharge_m3_s": 52}},
        },
    }
    weather = {
        first: {"slots": [
            {"valid": "07/12 13:00", "weather": "Cerah", "temperature": "35", "humidity": "65"},
            {"valid": "08/12 13:00", "weather": "Hujan Ringan", "temperature": "27", "humidity": "76"},
        ]},
        second: {"slots": [
            {"valid": "08/12 12:00", "weather": "Berawan", "temperature": "25", "humidity": "75"},
            {"valid": "08/12 13:00", "weather": "Hujan petir", "temperature": "24", "humidity": "85"},
        ]},
        third: {"slots": [
            {"valid": "08/12 13:00", "weather": "Hujan ringan", "temperature": "22", "humidity": "92"},
            {"valid": "09/12 13:00", "weather": "Cerah", "temperature": "32", "humidity": "68"},
        ]},
    }
    dashboard._show_village_data({"weather": weather, "h1": h1}, "Tanggal 08/12/2026 WIB")
    assert dashboard.forecast_heading.text() == "Prakiraan banjir (08/12/2026)"
    assert dashboard.retrieved_date.text() == "07/12/2026"
    assert dashboard.retrieved_time.text() == "Pukul 20:00 WIB"
    dashboard.retrieved_date.ensurePolished()
    dashboard.retrieved_time.ensurePolished()
    assert dashboard.retrieved_date.font().bold()
    assert not dashboard.retrieved_time.font().bold()
    assert dashboard.weather_value.text() == "Hujan ringan"
    assert dashboard.weather_detail.text().splitlines() == [
        "22–27 °C · Kelembapan 75–92%", f"12:00–13:00 WIB · 3/{len(villages)} wilayah",
    ]
    assert window.page_prediction.status.text() == "Tanggal 08/12/2026 WIB"
    model = window.page_prediction.table.model()
    assert model.rowCount() == 2
    assert model.index(0, 1).data() == villages[second][0]
    assert model.columnCount() == 5
    assert model.index(0, 3).data() == "Sangat tinggi"
    assert model.index(1, 3).data() == "Rendah"
    assert model.index(0, 4).data() == "20.0"
    assert model.index(1, 4).data() == "10.0"
    map_data = json.loads(dashboard.map_widget.bridge.getVillageData())
    assert map_data["h1"] == h1
    assert map_data["h1_groups"]["by_village"] == {first: 0, second: 3}
    assert dashboard.very_high_count.text() == "1 wilayah"
    assert dashboard.low_count.text() == "1 wilayah"

    dashboard._show_village_data({"weather": weather, "h1": {"target": "08/12/2026"}}, "Peringkat belum tersedia")
    assert dashboard.very_high_count.text() == "—"
    assert dashboard.low_count.text() == "—"
    assert dashboard.weather_value.text() == "Hujan ringan"
    assert dashboard.retrieved_date.text() == "—"
    assert dashboard.retrieved_time.isHidden()

    dashboard._show_village_data({"weather": {}, "h1": {}}, "Belum tersedia")
    assert dashboard.weather_value.text() == "—"
    assert dashboard.weather_detail.isHidden()
    window.close()


def test_prediction_opens_details_with_model_inputs_for_the_selected_region():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QPushButton

    from app.widgets.data_table import DataTable
    from app.widgets.summary_card import SummaryCard
    from config.settings import APP_DIR

    page = PredictionPage({"a": ("Desa uji A", "Kecamatan uji A"), "b": ("Desa uji B", "Kecamatan uji B")})
    page.setStyleSheet((APP_DIR / "styles" / "theme.qss").read_text(encoding="utf-8"))
    region_inputs = {"elevation_p10_m": 650.4, "built_up_share": 0.23, "report_days": 3, "rain_mm": 18.7}
    forecast = {
        "target": "09/12/2026",
        "river_time": "08/12/2026 07.00 WIB",
        "score_thresholds": [1.0, 2.0, 3.0],
        "rankings": {
            "a": region_inputs | {"rank": 2, "score": 0.7, "station": "Pos uji A", "river": None},
            "b": region_inputs | {
                "rank": 1, "score": 3.2, "station": "Pos uji B",
                "river": {"water_level_m": 2.55, "discharge_m3_s": 32.4},
            },
        },
    }

    page.resize(860, 540)
    page.show_prediction(forecast, "Dua wilayah berperingkat")
    page.show()
    try:
        QTest.qWait(50)
        model = page.table.model()
        row = model.index(0, 1)
        QTest.mouseClick(
            page.table.viewport(), Qt.MouseButton.LeftButton, pos=page.table.visualRect(row).center()
        )
        assert page.details_button.isEnabled()
        page.details_button.click()
        dialog = page.findChild(QDialog, "predictionDetails")
        assert dialog.isVisible()
        header = dialog.findChild(HeaderWidget)
        assert header.title_label.text() == "Desa uji B"
        assert header.subtitle_label.text() == "Kecamatan Kecamatan uji B · Prakiraan 09/12/2026 WIB"
        cards = {card.label_label.text(): card.value_label.text() for card in dialog.findChildren(SummaryCard)}
        assert cards == {"Peringkat": "1", "Kategori indeks banjir": "Sangat tinggi", "Skor indeks": "3.200"}
        details = dialog.findChild(DataTable)
        assert details.parentWidget().objectName() == "dataPanel"
        assert details.verticalScrollBar().maximum() == 0
        assert details.horizontalScrollBar().maximum() == 0
        assert [details.item(row, 1).text() for row in range(details.rowCount())] == [
            "18.7 mm", "3 hari", "650.4 m", "23.0%", "2.55 m", "32.40 m³/s",
        ]
        assert details.item(0, 1).textAlignment() & Qt.AlignmentFlag.AlignRight
        assert dialog.findChild(QLabel, "pageDetail").text() == "Pos BBWS Pos uji B · 08/12/2026 07.00 WIB"
        close = dialog.findChild(QPushButton)
        assert close.text() == "Tutup"
        assert dialog.focusWidget() is close
        close.click()
        QTest.qWait(20)
        assert page.findChild(QDialog, "predictionDetails") is None

        page.table.setCurrentIndex(model.index(1, 1))
        QTest.keyClick(page.table, Qt.Key.Key_Return)
        dialog = page.findChild(QDialog, "predictionDetails")
        assert dialog.isVisible()
        assert dialog.findChild(HeaderWidget).title_label.text() == "Desa uji A"
        details = dialog.findChild(DataTable)
        assert details.item(4, 1).text() == details.item(5, 1).text() == "—"
        assert dialog.findChild(QLabel, "pageDetail").text() == (
            "Pos BBWS Pos uji A · Pembacaan tinggi muka air dan debit belum tersedia."
        )
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        QTest.qWait(20)
        assert page.findChild(QDialog, "predictionDetails") is None

        page.show_prediction({}, "Prakiraan belum tersedia")
        assert not page.details_button.isEnabled()
    finally:
        page.close()


def test_prediction_reloads_full_visible_ranking_in_one_update():
    from PySide6.QtTest import QSignalSpy, QTest

    village_labels = {str(rank): (f"Kelurahan uji {rank}", "Kecamatan uji") for rank in range(1, 612)}
    first_snapshot = {
        code: {"rank": int(code), "rain_mm": 3, "river": None} for code in village_labels
    }
    next_snapshot = {
        code: result | {"rank": 612 - result["rank"], "rain_mm": 18}
        for code, result in first_snapshot.items()
    }
    page = PredictionPage(village_labels)
    page.resize(860, 580)
    model = page.table.model()
    resets = QSignalSpy(model.modelReset)
    page.show()
    try:
        page.show_prediction({"rankings": first_snapshot}, "Prakiraan pertama")
        QTest.qWait(50)
        assert model.rowCount() == 611
        assert model.index(0, 1).data() == "Kelurahan uji 1"

        page.show_prediction({"rankings": next_snapshot}, "Prakiraan terbaru")
        QTest.qWait(50)
        assert model.rowCount() == 611
        assert model.index(0, 1).data() == "Kelurahan uji 611"
        assert model.index(610, 1).data() == "Kelurahan uji 1"
        assert model.index(0, 3).data() == "Belum tersedia"
        assert model.index(0, 4).data() == "18.0"
        assert model.index(610, 0).data() == "611"
        assert resets.count() == 2

        page.show_prediction({"rankings": next_snapshot}, "Data telah diperiksa")
        assert resets.count() == 2
        assert page.status.text() == "Data telah diperiksa"

        page.show_prediction({}, "Prakiraan belum tersedia")
        assert resets.count() == 3
        assert model.rowCount() == 0
    finally:
        page.close()


def test_evaluation_can_open_without_the_model(monkeypatch, tmp_path):
    from src.ml import h1_unified

    monkeypatch.setattr(h1_unified, "MODEL", tmp_path / "missing.json")
    prediction = PredictionPage({})
    evaluation = EvaluationPage()
    assert prediction.table.model().rowCount() == 0
    assert evaluation.metrics_table.rowCount() == 0
    prediction.close()
    evaluation.close()


def test_evaluation_keeps_metrics_when_per_date_counts_are_unavailable(monkeypatch, tmp_path):
    from src.ml import h1_unified

    monkeypatch.setattr(h1_unified, "SCORE_BANDS", tmp_path / "missing.json")
    evaluation = EvaluationPage()
    try:
        assert evaluation.metrics_table.rowCount() == 2
        assert evaluation.dates_table is None
        assert "Rincian per tanggal belum tersedia untuk model ini." in {
            label.text() for label in evaluation.findChildren(QLabel)
        }
    finally:
        evaluation.close()


def test_rainfall_evaluation_retries_and_uses_verified_legacy_archive(monkeypatch, tmp_path):
    from app.pages import evaluation_page
    from src.data import ecmwf_forecast_archive as archive

    path = tmp_path / "data/CAIST_BACKTEST_V5/study_fixture/evaluations"
    records = [
        {"method": "mir", "lead_start_hours": lead, "weighted_mm": x, "chirps_mm": y}
        for lead in (0, 24, 48) for x, y in ((0, 1), (1, 0), (2, 2))
    ]
    records.extend((
        {"method": "mir", "lead_start_hours": 0, "weighted_mm": None, "chirps_mm": 20},
        {"method": "voronoi", "lead_start_hours": 0, "weighted_mm": 20, "chirps_mm": 1},
    ))
    load_evaluation = evaluation_page._rainfall_evaluation
    monkeypatch.setattr(evaluation_page, "_rainfall_evaluation", lambda: load_evaluation(tmp_path))
    page = EvaluationPage()
    try:
        assert page.rainfall_table is None
        assert not page.rainfall_histogram.lead_picker.isEnabled()
        page.reveal_statistic("kendall")
        archive.publish(path, "evaluation_01", {
            "forecast_verification.csv": archive.csv_bytes(list(records[0]), records),
            "quality_report.json": archive.json_bytes({"study_period": ["2024-01-01", "2024-12-31"]}),
        })
        (path / "evaluation_02").mkdir()
        page._rainfall_retry.click()
        assert "2024-01-01–2024-12-31" in page._rainfall_status.text()
        assert page._rainfall_retry.isHidden()
        assert page.rainfall_table.rowCount() == 3
        assert [page.rainfall_table.item(row, 4).text() for row in range(3)] == ["0.33"] * 3
        assert page.rainfall_histogram.lead_picker.isEnabled()
        assert sum(bar.get_height() for bar in page.rainfall_histogram.axes.patches) == 3
        assert page.wilcoxon_table.rowCount() == 0
    finally:
        page.close()


def test_widgets_instantiable():
    sidebar = SidebarWidget()
    assert sidebar is not None
    assert sidebar.menu.count() == 7

    header = HeaderWidget()
    assert header is not None

    map_ph = MapPlaceholderWidget()
    assert map_ph is not None

    empty = EmptyStateWidget()
    assert empty is not None
