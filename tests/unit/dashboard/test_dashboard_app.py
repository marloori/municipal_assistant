"""The Streamlit page renders, headless, over demo spans (no Phoenix, no browser)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest
from municipal_dashboard import charts, launch, metrics
from municipal_dashboard.demo import demo_fixture
from streamlit.testing.v1 import AppTest

APP = Path(launch.__file__).with_name("app.py")


@pytest.fixture
def fixture_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "spans.json"
    path.write_text(json.dumps(demo_fixture()), encoding="utf-8")
    monkeypatch.setenv("DASHBOARD_FIXTURE", str(path))
    monkeypatch.setenv("PHOENIX_PROJECT_NAME", "municipal-assistant")
    monkeypatch.setenv("DASHBOARD_PRICE_INPUT_PER_MTOK", "0.25")
    monkeypatch.setenv("DASHBOARD_PRICE_OUTPUT_PER_MTOK", "2")
    from municipal_assistant.config import get_settings

    get_settings.cache_clear()
    yield path
    get_settings.cache_clear()


def run_app(window: str = "6 hours") -> AppTest:
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    app.sidebar.selectbox[0].select(window)
    app.run()
    return app


def page_text(app: AppTest) -> str:
    return " ".join(m.value for m in app.markdown) + " ".join(c.value for c in app.caption)


def test_the_live_page_renders_the_demo_spans(fixture_file: Path) -> None:
    app = run_app()
    assert not app.exception, app.exception
    text = page_text(app)
    assert "Demo data" in text  # a fixture is never mistaken for a measurement
    for label in (
        "Chat turns",
        "Task success",
        "Cost per answer",
        "Grounded answers",
        "Tool faults",
    ):
        assert label in text
    assert "of 60" in text  # task success shows its denominator
    assert len(app.get("plotly_chart")) >= 8


def test_an_empty_window_is_said_not_drawn_as_zero(fixture_file: Path) -> None:
    fixture_file.write_text(json.dumps({"municipal-assistant": [], "evaluators": []}))
    app = run_app("15 minutes")
    assert not app.exception, app.exception
    assert "no data in this window" in page_text(app)


def test_cost_charts_ask_for_prices_when_none_are_set() -> None:
    unknown = metrics.Prices(None, None)
    series = pd.DataFrame(
        {
            "bucket": [pd.Timestamp("2026-12-01", tz="UTC")],
            "cumulative_cost": [float("nan")],
            "cost_per_answer": [float("nan")],
            "running_cost_per_answer": [float("nan")],
        }
    )
    figure = charts.cumulative_cost(series, unknown.currency)
    assert "DASHBOARD_PRICE" in figure.layout.annotations[0].text


def test_the_launcher_binds_to_localhost_with_the_theme() -> None:
    args = launch.streamlit_args(8501, "127.0.0.1")
    assert args[:3] == ["streamlit", "run", str(APP)]
    assert "--server.address=127.0.0.1" in args
    assert "--browser.gatherUsageStats=false" in args
    assert any(a.startswith("--theme.backgroundColor=") for a in args)


def test_the_header_shows_the_prompt_in_production_and_its_scores(fixture_file: Path) -> None:
    app = run_app()
    assert not app.exception, app.exception
    text = page_text(app)
    assert "Prompt in production" in text
    assert "system v4" in text  # the newest live agent.run of the demo spans
    assert "Agent suite · pass rate" in text and "RAG suite · pass rate" in text
    assert "pts vs v3" in text  # compared with the other prompt on the same dataset version


def test_the_offline_and_prompts_tabs_render(fixture_file: Path) -> None:
    app = run_app()
    assert not app.exception, app.exception
    assert [tab.label for tab in app.tabs] == ["Live", "Offline evaluation", "Prompts"]
    assert app.radio[0].options == ["Agent suite", "RAG suite"]
    app.radio[0].set_value("rag").run()
    assert not app.exception, app.exception
    text = page_text(app)
    assert "Selected in .env" in text and "On disk" in text
