"""Stand-ins for the three outside parties: a Karoo file, intervals.icu and Garmin Connect."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
from fit_file_faker.vendor.fit_tool.fit_file_builder import FitFileBuilder
from fit_file_faker.vendor.fit_tool.profile.messages.activity_message import ActivityMessage
from fit_file_faker.vendor.fit_tool.profile.messages.device_info_message import DeviceInfoMessage
from fit_file_faker.vendor.fit_tool.profile.messages.event_message import EventMessage
from fit_file_faker.vendor.fit_tool.profile.messages.file_id_message import FileIdMessage
from fit_file_faker.vendor.fit_tool.profile.messages.lap_message import LapMessage
from fit_file_faker.vendor.fit_tool.profile.messages.record_message import RecordMessage
from fit_file_faker.vendor.fit_tool.profile.messages.session_message import SessionMessage
from fit_file_faker.vendor.fit_tool.profile.profile_type import Event, EventType, FileType, Manufacturer, Sport
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from karoo_to_garmin.fit import Device
from karoo_to_garmin.intervals import Client

EDGE = Device(product=4440, unit_id=3000000001, software_version=3133)
KAROO_SERIAL = 261000001
START = datetime(2026, 10, 3, 9, 30, 0, tzinfo=UTC)


def karoo_fit(seconds: int = 30, manufacturer: int = Manufacturer.HAMMERHEAD.value) -> bytes:
    """A small ride the way a Karoo writes it: itself as file creator and as device 0."""
    start = int(START.timestamp() * 1000)
    end = start + seconds * 1000
    builder = FitFileBuilder(auto_define=True, min_string_size=50)

    file_id = FileIdMessage()
    file_id.type = FileType.ACTIVITY
    file_id.manufacturer = manufacturer
    file_id.product = 3
    file_id.serial_number = KAROO_SERIAL
    file_id.product_name = "Karoo"
    file_id.time_created = start
    builder.add(file_id)

    device = DeviceInfoMessage()
    device.timestamp = start
    device.device_index = 0
    device.manufacturer = manufacturer
    device.product = 3
    device.serial_number = KAROO_SERIAL
    device.product_name = "Karoo"
    device.source_type = 5  # local
    builder.add(device)

    timer = EventMessage()
    timer.event = Event.TIMER
    timer.event_type = EventType.START
    timer.timestamp = start
    builder.add(timer)

    for second in range(seconds):
        record = RecordMessage()
        record.timestamp = start + second * 1000
        record.position_lat = 54.5 + second * 0.0001
        record.position_long = 13.6
        record.distance = second * 8.0
        record.power = 180 + second
        record.heart_rate = 140
        builder.add(record)

    lap = LapMessage()
    lap.timestamp = end
    lap.start_time = start
    lap.total_elapsed_time = seconds
    lap.total_timer_time = seconds
    lap.total_distance = seconds * 8.0
    builder.add(lap)

    session = SessionMessage()
    session.timestamp = end
    session.start_time = start
    session.sport = Sport.CYCLING
    session.total_elapsed_time = seconds
    session.total_timer_time = seconds
    session.total_distance = seconds * 8.0
    builder.add(session)

    activity = ActivityMessage()
    activity.timestamp = end
    activity.total_timer_time = seconds
    activity.num_sessions = 1
    builder.add(activity)

    return builder.build().to_bytes()


def activity(activity_id: str, start: str, device: str = "HAMMERHEAD Karoo", **extra) -> dict:
    """One entry of intervals.icu's activity list, cut down to what the client reads."""
    return {
        "id": activity_id,
        "start_date_local": start,
        "name": f"Ride {activity_id}",
        "type": "Ride",
        "distance": 42000.0,
        "moving_time": 7200,
        "device_name": device,
        "source": "MANUAL" if device is None else "OAUTH_CLIENT" if "karoo" in device.lower() else "GARMIN_CONNECT",
        **extra,
    }


def garmin_copy(original: dict) -> dict:
    """The same ride as Garmin Connect delivers it: new id and name, same start, the faked device."""
    return {
        **original,
        "id": f"g-{original['id']}",
        "name": "Springfield Cycling",
        "device_name": "Garmin Edge 1050",
        "source": "GARMIN_CONNECT",
    }


class FakeIntervals:
    """An intervals.icu that serves an activity list and one FIT file for every activity.

    Deleting an activity removes it from the list. ``late`` makes copies from
    Garmin wait in ``on_the_way`` until ``deliver()`` is called, like a sync
    that takes its time.
    """

    def __init__(self, activities: list[dict], fit: bytes | None = None, status: int = 200, late: bool = False) -> None:
        self.activities = list(activities)
        # The sync from Garmin Connect is switched on, for every activity type.
        self.athlete = {"icu_garmin_sync_activities": True, "garmin_sync_activity_types": None}
        self.late = late
        self.on_the_way: list[dict] = []
        self.deleted: list[str] = []
        self.fit = fit if fit is not None else karoo_fit()
        self.status = status
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, text="nope")
        if request.method == "DELETE":
            activity_id = request.url.path.rsplit("/", 1)[1]
            self.deleted.append(activity_id)
            self.activities = [a for a in self.activities if a["id"] != activity_id]
            return httpx.Response(200, json={})
        if request.url.path.endswith("/activities"):
            return httpx.Response(200, json=self.activities)
        if "/athlete/" in request.url.path:
            return httpx.Response(200, json=self.athlete)
        return httpx.Response(200, content=self.fit)

    def client(self, api_key: str = "testkey", athlete_id: str = "0") -> Client:
        return Client(api_key, athlete_id, transport=httpx.MockTransport(self.handler))

    def receive_copy(self, filename: str) -> None:
        """Garmin Connect passing on the ride it was just given, named by the uploaded file."""
        activity_id = Path(filename).stem.split("_", 1)[1]
        original = next(a for a in self.activities if a["id"] == activity_id)
        (self.on_the_way if self.late else self.activities).append(garmin_copy(original))

    def deliver(self) -> None:
        self.activities += self.on_the_way
        self.on_the_way = []

    @property
    def downloads(self) -> list[str]:
        return [r.url.path for r in self.requests if r.url.path.endswith("/file")]


class Response:
    """What garminconnect attaches to an error: Garmin's answer, of which only the status is read."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeGarmin:
    """A Garmin Connect account that records logins and uploads instead of doing them.

    ``tokens`` says what a login from the token directory does: "valid", "expired"
    or "none". ``uploads`` maps a file name to the HTTP status Garmin answers it
    with, if not 201. Two made-up codes stand for errors the library raises
    under their own class: 427 for a rate limit, 498 for a lost login.
    ``result`` replaces Garmin's usual answer to an upload. ``sends_back_to`` is
    the intervals.icu that receives a copy of every new activity, the way a
    connected account does.
    """

    def __init__(
        self,
        tokens: str = "valid",
        uploads: dict[str, int] | None = None,
        login_error=None,
        result: dict | None = None,
        sends_back_to: FakeIntervals | None = None,
    ) -> None:
        self.tokens = tokens
        self.result = result
        self.sends_back_to = sends_back_to
        self.upload_status = uploads or {}
        self.login_error = login_error
        self.logins: list[tuple[str | None, str | None]] = []
        self.uploaded: list[str] = []
        self.mfa_codes: list[str] = []
        self.wants_mfa = False

    def api(self, email=None, password=None, prompt_mfa=None):
        """Stands in for the garminconnect.Garmin constructor."""
        self._credentials = (email, password)
        self._prompt_mfa = prompt_mfa
        return self

    def login(self, tokenstore: str) -> None:
        self.logins.append(self._credentials)
        if self.login_error:
            raise self.login_error
        if self._credentials == (None, None):
            if self.tokens != "valid":
                raise GarminConnectAuthenticationError("Username and password are required")
            return
        if self.wants_mfa:
            self.mfa_codes.append(self._prompt_mfa())
        Path(tokenstore, "garmin_tokens.json").write_text("{}")

    def upload_activity(self, path: str) -> dict:
        """Answers the way the library does: Garmin's reply already parsed, or an error with the response."""
        name = Path(path).name
        status = self.upload_status.get(name, 201)
        if status == 427:
            raise GarminConnectTooManyRequestsError("slow down")
        if status == 498:
            raise GarminConnectAuthenticationError("token gone")
        if status >= 400:
            error = GarminConnectConnectionError(f"API Error {status}")
            error.response = Response(status)
            raise error
        self.uploaded.append(name)
        if self.sends_back_to:
            self.sends_back_to.receive_copy(name)
        if self.result is not None:
            return self.result
        return {"detailedImportResult": {"successes": [{"internalId": 1000 + len(self.uploaded)}]}}
