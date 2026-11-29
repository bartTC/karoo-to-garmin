import gzip
from datetime import UTC, date, datetime

import httpx
import pytest
from fit_file_faker.vendor.fit_tool.profile.profile_type import SubSport

from karoo_to_garmin.errors import IntervalsAuthError, IntervalsError
from karoo_to_garmin.intervals import (
    INDOOR,
    SUB_SPORTS,
    Activity,
    Client,
    garmin_copies,
    karoo_rides,
)
from tests.helpers import FakeIntervals, activity, garmin_copy

SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))


def listed(*entries: dict) -> list[Activity]:
    """What the client makes of these entries of intervals.icu's activity list."""
    return FakeIntervals(list(entries)).client().activities(*SEPTEMBER)


def test_only_karoo_rides_come_back_oldest_first():
    site = FakeIntervals(
        [
            activity("i3", "2026-09-09T13:05:00"),
            activity("i2", "2026-09-06T08:00:00", device="Garmin Forerunner 965"),
            activity("i4", "2026-09-07T08:00:00", device="Garmin Edge 1050"),
            activity("i5", "2026-09-07T09:00:00", device=None),
            activity("i1", "2026-09-02T17:10:07"),
        ]
    )
    rides = karoo_rides(site.client().activities(*SEPTEMBER))
    assert [r.id for r in rides] == ["i1", "i3"]
    assert rides[0] == Activity(
        id="i1",
        start=datetime(2026, 9, 2, 17, 10, 7),
        name="Ride i1",
        type="Ride",
        distance=42000.0,
        moving_time=7200,
        device="HAMMERHEAD Karoo",
        source="OAUTH_CLIENT",
        start_utc=datetime(2026, 9, 2, 17, 10, 7, tzinfo=UTC),
        calories=650,
        work=600000,
    )


def test_request_names_the_athlete_the_dates_and_the_key():
    site = FakeIntervals([])
    site.client(api_key="secret", athlete_id="i12345").activities(*SEPTEMBER)
    [request] = site.requests
    assert request.url.path == "/api/v1/athlete/i12345/activities"
    assert dict(request.url.params) == {"oldest": "2026-09-01", "newest": "2026-09-30"}
    assert (
        request.headers["authorization"]
        == httpx.BasicAuth("API_KEY", "secret")._auth_header
    )
    assert request.headers["user-agent"].startswith("karoo-to-garmin/")


def test_missing_fields_do_not_break_a_ride():
    bare = activity(
        "i1",
        "2026-09-02T17:10:07",
        name=None,
        distance=None,
        moving_time=None,
        calories=None,
    )
    del bare["icu_joules"], bare["trainer"]
    [ride] = karoo_rides(listed(bare))
    assert (ride.name, ride.distance, ride.moving_time) == ("", 0.0, 0)
    assert (ride.calories, ride.work, ride.sub_sport) == (None, None, None)


def test_start_utc_is_the_same_moment_whatever_the_local_clock_says():
    # A ride in Berlin in summer: 10:15 on the wall, 08:15 in UTC.
    ride = activity("i1", "2026-09-02T10:15:54", start_date="2026-09-02T08:15:54Z")
    [found] = karoo_rides(listed(ride))
    assert found.start == datetime(2026, 9, 2, 10, 15, 54)
    assert found.start_utc == datetime(2026, 9, 2, 8, 15, 54, tzinfo=UTC)


@pytest.mark.parametrize(
    ("fields", "sub_sport"),
    [
        ({"type": "Ride"}, None),
        ({"type": "GravelRide"}, "gravel_cycling"),
        ({"type": "MountainBikeRide"}, "mountain"),
        ({"type": "Ride", "trainer": True}, "indoor_cycling"),
        ({"type": "Ride", "trainer": False}, None),
        # What the rider called it beats the trainer flag.
        ({"type": "VirtualRide", "trainer": True}, "virtual_activity"),
    ],
)
def test_sub_sport_follows_the_activity_type_and_the_trainer_flag(fields, sub_sport):
    [ride] = karoo_rides(listed(activity("i1", "2026-09-02T17:10:07", **fields)))
    assert ride.sub_sport == sub_sport


def test_every_sub_sport_is_one_the_fit_profile_knows():
    for name in [*SUB_SPORTS.values(), INDOOR]:
        assert name.upper() in SubSport.__members__


def test_filename_sorts_by_date_and_keeps_the_id():
    ride = Activity(
        id="i12345678",
        start=datetime(2026, 10, 3, 9, 30, 0),
        start_utc=datetime(2026, 10, 3, 9, 30, 0, tzinfo=UTC),
        name="Morning Ride",
        type="Ride",
        distance=0,
        moving_time=0,
    )
    assert ride.filename == "2026-10-03_i12345678.fit"


@pytest.mark.parametrize("wrap", [lambda b: b, gzip.compress])
def test_original_file_is_unpacked_when_gzipped(wrap):
    site = FakeIntervals([], fit=wrap(b"\x0e\x20FITDATA"))
    assert site.client().original_file("i1") == b"\x0e\x20FITDATA"
    assert site.downloads == ["/api/v1/activity/i1/file"]


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key_is_an_auth_error(status):
    with pytest.raises(IntervalsAuthError, match=f"HTTP {status}") as info:
        FakeIntervals([], status=status).client().activities(*SEPTEMBER)
    assert info.value.status_code == status


def test_other_http_errors_carry_the_status_and_the_answer():
    with pytest.raises(IntervalsError, match="HTTP 500 on GET /activity/i1/file: nope"):
        FakeIntervals([], status=500).client().original_file("i1")


def test_network_failure_is_an_intervals_error():
    def offline(request):
        msg = "no route"
        raise httpx.ConnectError(msg)

    client = Client("k", transport=httpx.MockTransport(offline))
    with pytest.raises(
        IntervalsError, match=r"Could not reach intervals\.icu: no route"
    ):
        client.activities(*SEPTEMBER)


@pytest.mark.parametrize(
    ("settings", "delivers"),
    [
        (
            {"icu_garmin_sync_activities": True, "garmin_sync_activity_types": None},
            True,
        ),
        (
            {
                "icu_garmin_sync_activities": True,
                "garmin_sync_activity_types": ["Run", "Ride"],
            },
            True,
        ),
        (
            {
                "icu_garmin_sync_activities": True,
                "garmin_sync_activity_types": ["GravelRide"],
            },
            True,
        ),
        # Only runs, swims and hikes are taken from Garmin: an uploaded ride does
        # not come back.
        (
            {
                "icu_garmin_sync_activities": True,
                "garmin_sync_activity_types": ["Run", "Swim", "Hike"],
            },
            False,
        ),
        (
            {"icu_garmin_sync_activities": False, "garmin_sync_activity_types": None},
            False,
        ),
        # An account that never connected Garmin.
        ({}, False),
    ],
)
def test_garmin_delivers_rides_follows_the_athletes_sync_settings(settings, delivers):
    site = FakeIntervals([])
    site.athlete = settings
    assert site.client(athlete_id="i12345").garmin_delivers_rides() is delivers
    assert site.requests[-1].url.path == "/api/v1/athlete/i12345"


KAROO_RIDE = activity("i1", "2026-09-02T17:10:07")


def test_a_copy_is_the_garmin_activity_starting_when_a_karoo_ride_does():
    copies = garmin_copies(listed(KAROO_RIDE, garmin_copy(KAROO_RIDE)))
    assert [(c.id, c.name) for c in copies] == [("g-i1", "Springfield Cycling")]


@pytest.mark.parametrize(
    "other",
    [
        # A run on the watch the same afternoon.
        activity("i2", "2026-09-02T19:30:00", device="Garmin Forerunner 965"),
        # Started one second after the Karoo: not the rewritten file, whatever it is.
        activity("i2", "2026-09-02T17:10:08", device="Garmin Edge 1050"),
        # Same second, but it did not come through Garmin Connect.
        activity(
            "i2", "2026-09-02T17:10:07", device="Garmin Edge 1050", source="UPLOAD"
        ),
        activity("i2", "2026-09-02T17:10:07", device=None),
    ],
)
def test_other_activities_are_never_taken_for_a_copy(other):
    assert garmin_copies(listed(KAROO_RIDE, other)) == []


def test_garmin_activity_without_its_karoo_original_is_not_a_copy():
    # If the Karoo ride is gone, the Garmin version is the only one left and has
    # to stay.
    assert garmin_copies(listed(garmin_copy(KAROO_RIDE))) == []


def test_the_karoo_original_is_never_among_the_copies():
    second = activity("i5", "2026-09-05T11:00:00")
    copies = garmin_copies(
        listed(KAROO_RIDE, second, garmin_copy(second), garmin_copy(KAROO_RIDE))
    )
    assert [c.id for c in copies] == ["g-i1", "g-i5"]


def test_delete_activity_removes_exactly_that_activity():
    site = FakeIntervals([KAROO_RIDE, garmin_copy(KAROO_RIDE)])
    site.client().delete_activity("g-i1")
    [request] = site.requests
    assert (request.method, request.url.path) == ("DELETE", "/api/v1/activity/g-i1")
    assert [a["id"] for a in site.activities] == ["i1"]
