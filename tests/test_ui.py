from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


def test_app_boots_without_exception():
    app = AppTest.from_file(APP, default_timeout=60)
    app.run()
    assert not app.exception
    assert app.title[0].value == "🏨 Hotel Rate Agent"


def test_sidebar_offers_demo_cities():
    app = AppTest.from_file(APP, default_timeout=60)
    app.run()
    locations = app.selectbox[0].options
    assert "Goa" in locations
    assert "Manali" in locations
    assert "Jaipur" in locations
