"""Verify progress and completion for each manual refresh entry point."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.main_window import MainWindow  # noqa: E402
from app.pages import dashboard_page  # noqa: E402
from app.widgets import archive_refresh, bmkg_forecast, ecmwf_rainfall  # noqa: E402
from app.widgets.loading_popup import LoadingPopup  # noqa: E402


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def capture_jobs(monkeypatch, module):
    jobs = []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(module, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    return jobs


@pytest.mark.parametrize(("module", "factory", "reader", "status"), [
    (bmkg_forecast, lambda: bmkg_forecast.BmkgForecastWidget([]), "load_latest_weather", "archive_status"),
    (ecmwf_rainfall, ecmwf_rainfall.EcmwfRainfallWidget, "load_latest_rainfall", "status"),
])
def test_archive_reload_shows_progress_until_success_or_error(app, monkeypatch, module, factory, reader, status):
    jobs = capture_jobs(monkeypatch, archive_refresh)
    calls = []

    def read_archive():
        calls.append(None)
        if len(calls) == 3:
            raise ValueError("invalid test archive")
        return None

    monkeypatch.setattr(module, reader, read_archive)
    page = factory()
    page.show()
    try:
        popup = page.findChild(LoadingPopup)
        button = page.reload_button
        assert len(calls) == 1
        assert not popup.isVisible()
        assert not jobs

        for attempt in (1, 2):
            button.click()
            assert len(calls) == attempt
            assert len(jobs) == 1
            assert popup.isVisible()
            assert popup.bar.minimum() == popup.bar.maximum() == 0
            assert not button.isEnabled()

            button.click()
            assert len(jobs) == 1
            jobs.pop().run()
            assert not popup.isVisible()
            assert button.isEnabled()

        assert "gagal diverifikasi" in getattr(page, status).text()
    finally:
        page.close()


def test_h1_refresh_shows_the_same_popup_from_both_menus(app, monkeypatch):
    jobs = capture_jobs(monkeypatch, dashboard_page)
    window = MainWindow()
    dashboard = window.page_dashboard
    prediction = window.page_prediction
    popup = dashboard.findChild(LoadingPopup)
    window.show()
    try:
        app.processEvents()
        assert len(jobs) == 1
        assert not popup.isVisible()
        job = jobs.pop()
        job.result.finished.emit()

        dashboard.reload_button.click()
        assert len(jobs) == 1
        assert popup.isVisible()
        assert not dashboard.reload_button.isEnabled()
        job = jobs.pop()
        job.result.river_requested.emit("2026-12-09")
        assert "tinggi muka air dan debit" in popup.message.text()
        job.result.finished.emit()
        assert not popup.isVisible()

        window.sidebar.menu.setCurrentRow(2)
        assert window.stack.currentWidget() is prediction
        assert len(jobs) == 1
        assert not popup.isVisible()
        job = jobs.pop()
        job.result.finished.emit()

        prediction.reload_button.click()
        assert len(jobs) == 1
        assert popup.isVisible()
        assert not prediction.reload_button.isEnabled()
        job = jobs.pop()
        job.result.loaded.emit({"weather": {}, "h1": {}}, "Data model H+1 gagal dibaca.")
        job.result.finished.emit()
        assert not popup.isVisible()
        assert prediction.reload_button.isEnabled()
        assert prediction.status.text() == "Data model H+1 gagal dibaca."
    finally:
        window.close()
