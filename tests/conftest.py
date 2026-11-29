from datetime import date

import pytest
from rich.console import Console

from karoo_to_garmin import cli


class Today(date):
    """The day the tests take place, so "the last 90 days" does not move with the calendar."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 10, 4)


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    """Keep the developer's own .env, Garmin tokens and FIT files out of every test.

    run() loads the .env of the working directory, which here is the project
    with real credentials in it. A test that picked them up could reach the
    real intervals.icu, or worse, the real Garmin account.
    """
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **kw: None)
    for name in (
        "INTERVALS_ICU_API_KEY", "INTERVALS_ICU_ATHLETE_ID", "GARMIN_UNIT_ID", "GARMIN_PRODUCT_ID",
        "GARMIN_SOFTWARE_VERSION", "GARMIN_EMAIL", "GARMIN_PASSWORD",
    ):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "console", Console(width=120, highlight=False))
    monkeypatch.setattr(cli, "date", Today)
    # No test should sit out the minute a real run gives Garmin to send a ride back.
    monkeypatch.setattr(cli, "COPY_WAIT", 0)
