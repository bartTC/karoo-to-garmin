import json
from datetime import UTC, datetime

from karoo_to_garmin.garmin import DUPLICATE, UPLOADED, Upload
from karoo_to_garmin.intervals import Activity
from karoo_to_garmin.store import Store

RIDE = Activity(
    id="i1",
    start=datetime(2026, 10, 3, 9, 30, 0),
    start_utc=datetime(2026, 10, 3, 9, 30, 0, tzinfo=UTC),
    name="Café loop",
    type="Ride",
    distance=42000.0,
    moving_time=7200,
)
OTHER = Activity(
    id="i2",
    start=datetime(2026, 11, 30, 9, 0, 0),
    start_utc=datetime(2026, 11, 30, 9, 0, 0, tzinfo=UTC),
    name="Morning Ride",
    type="Ride",
    distance=1000.0,
    moving_time=600,
)


def test_paths_keep_originals_and_copies_apart(tmp_path):
    store = Store(tmp_path / "fit")
    assert store.original(RIDE) == tmp_path / "fit" / "original" / "2026-10-03_i1.fit"
    assert store.converted(RIDE) == tmp_path / "fit" / "garmin" / "2026-10-03_i1.fit"


def test_a_new_store_has_uploaded_nothing(tmp_path):
    assert not Store(tmp_path / "fit").is_uploaded(RIDE)


def test_uploads_are_remembered_across_runs(tmp_path):
    store = Store(tmp_path / "fit")
    store.mark_uploaded(RIDE, Upload(UPLOADED, 4711))
    store.mark_uploaded(OTHER, Upload(DUPLICATE))

    again = Store(tmp_path / "fit")
    assert again.is_uploaded(RIDE)
    assert again.is_uploaded(OTHER)
    record = json.loads(
        (tmp_path / "fit" / "uploaded.json").read_text(encoding="utf-8")
    )
    assert record["i1"]["garmin_activity_id"] == 4711
    assert record["i1"]["name"] == "Café loop"
    assert record["i2"]["status"] == "duplicate"
    assert sorted(p.name for p in (tmp_path / "fit").iterdir()) == ["uploaded.json"]


def test_a_forgotten_ride_counts_as_not_uploaded_again(tmp_path):
    store = Store(tmp_path / "fit")
    store.mark_uploaded(RIDE, Upload(UPLOADED, 4711))
    store.mark_uploaded(OTHER, Upload(UPLOADED, 4712))
    store.forget(RIDE)

    again = Store(tmp_path / "fit")
    assert not again.is_uploaded(RIDE)
    assert again.is_uploaded(OTHER)


def test_forgetting_a_ride_that_was_never_uploaded_is_harmless(tmp_path):
    store = Store(tmp_path / "fit")
    store.forget(RIDE)
    assert not store.is_uploaded(RIDE)
