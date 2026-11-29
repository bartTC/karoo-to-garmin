"""Stand-ins for the outside parties: a Karoo file, intervals.icu, Garmin Connect."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Self
lazy from collections.abc import Callable

import httpx
from fit_file_faker.vendor.fit_tool.data_message import DataMessage
from fit_file_faker.vendor.fit_tool.fit_file_builder import FitFileBuilder
from fit_file_faker.vendor.fit_tool.profile.messages.activity_message import (
    ActivityMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.device_info_message import (
    DeviceInfoMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.event_message import (
    EventMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.file_id_message import (
    FileIdMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.lap_message import LapMessage
from fit_file_faker.vendor.fit_tool.profile.messages.record_message import (
    RecordMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.session_message import (
    SessionMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.sport_message import (
    SportMessage,
)
from fit_file_faker.vendor.fit_tool.profile.profile_type import (
    Event,
    EventType,
    FileType,
    Manufacturer,
    Sport,
    SubSport,
)
from garmin_fit_sdk import Decoder, Stream
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from karoo_to_garmin.fit import Device
from karoo_to_garmin.intervals import Client

EDGE = Device(product=4440, unit_id=3000000001, software_version=3133)
KAROO_SERIAL = 261000001
LOCAL = 5  # FIT source type of the recording device itself
START = datetime(2026, 10, 3, 9, 30, 0, tzinfo=UTC)


def karoo_fit(
    seconds: int = 30,
    manufacturer: int = Manufacturer.HAMMERHEAD.value,
    start: datetime = START,
    calories: int | None = None,
) -> bytes:
    """
    A small ride the way a Karoo writes it: itself as file creator and as device 0.

    As on the real thing the session starts a second before the first recorded
    point, there are no calories and no work in it, and the sport is plain cycling.
    ``calories`` is for the file of a device that does count them.
    """
    begin = int(start.timestamp() * 1000)
    end = begin + seconds * 1000
    karoo = {
        "manufacturer": manufacturer,
        "product": 3,
        "serial_number": KAROO_SERIAL,
        "product_name": "Karoo",
    }
    totals = {
        "total_elapsed_time": seconds,
        "total_timer_time": seconds,
        "total_distance": seconds * 8.0,
    }
    counted = {} if calories is None else {"total_calories": calories}
    messages = [
        _message(FileIdMessage, type=FileType.ACTIVITY, time_created=begin, **karoo),
        _message(
            DeviceInfoMessage,
            timestamp=begin,
            device_index=0,
            source_type=LOCAL,
            **karoo,
        ),
        _message(
            EventMessage, event=Event.TIMER, event_type=EventType.START, timestamp=begin
        ),
        *(_record(begin, second) for second in range(seconds)),
        _message(LapMessage, timestamp=end, start_time=begin, **totals),
        _message(
            SessionMessage,
            timestamp=end,
            start_time=begin - 1000,
            sport=Sport.CYCLING,
            **totals,
            **counted,
        ),
        _message(SportMessage, sport=Sport.CYCLING, sub_sport=SubSport.GENERIC),
        _message(
            ActivityMessage, timestamp=end, total_timer_time=seconds, num_sessions=1
        ),
    ]
    builder = FitFileBuilder(auto_define=True, min_string_size=50)
    for message in messages:
        builder.add(message)
    return builder.build().to_bytes()


def _record(begin: int, second: int) -> RecordMessage:
    """One recorded point: riding north at a steady 8 m/s, the power creeping up."""
    return _message(
        RecordMessage,
        timestamp=begin + second * 1000,
        position_lat=54.5 + second * 0.0001,
        position_long=13.6,
        distance=second * 8.0,
        power=180 + second,
        heart_rate=140,
    )


def _message[M: DataMessage](kind: type[M], **fields: object) -> M:
    """A FIT message of the given kind with these fields set."""
    message = kind()
    for name, value in fields.items():
        setattr(message, name, value)
    return message


def activity(
    activity_id: str,
    start: str,
    device: str | None = "HAMMERHEAD Karoo",
    **extra: object,
) -> dict:
    """One entry of intervals.icu's activity list, cut down to what the client reads."""
    return {
        "id": activity_id,
        "start_date_local": start,
        # The tests ride in UTC, so both clocks agree.
        "start_date": f"{start}Z",
        "calories": 650,
        "icu_joules": 600000,
        "trainer": None,
        "name": f"Ride {activity_id}",
        "type": "Ride",
        "distance": 42000.0,
        "moving_time": 7200,
        "device_name": device,
        "source": "MANUAL"
        if device is None
        else "OAUTH_CLIENT"
        if "karoo" in device.lower()
        else "GARMIN_CONNECT",
        **extra,
    }


def garmin_copy(original: dict) -> dict:
    """The same ride as Garmin Connect delivers it: new id and name, same start."""
    return {
        **original,
        "id": f"g-{original['id']}",
        "name": "Springfield Cycling",
        "device_name": "Garmin Edge 1050",
        "source": "GARMIN_CONNECT",
    }


class FakeIntervals:
    """
    An intervals.icu that serves an activity list and a FIT file per activity.

    Deleting an activity removes it from the list. ``late`` makes copies from
    Garmin wait in ``on_the_way`` until ``deliver()`` is called, like a sync
    that takes its time.
    """

    def __init__(
        self,
        activities: list[dict],
        fit: bytes | None = None,
        status: int = 200,
        late: bool = False,
    ) -> None:
        """Start with these activities; the settings say Garmin delivers everything."""
        self.activities = list(activities)
        self.fixed_fit = fit
        # The sync from Garmin Connect is switched on, for every activity type.
        self.athlete = {
            "icu_garmin_sync_activities": True,
            "garmin_sync_activity_types": None,
        }
        self.late = late
        self.on_the_way: list[dict] = []
        self.deleted: list[str] = []
        self.status = status
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Answer one request the way intervals.icu would, and remember it."""
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, text="nope")
        if request.method == "DELETE":
            activity_id = request.url.path.rsplit("/", 1)[1]
            self.deleted.append(activity_id)
            self.activities = [a for a in self.activities if a["id"] != activity_id]
            return httpx.Response(200, json={})
        if request.url.path.endswith("/activities"):
            oldest, newest = request.url.params["oldest"], request.url.params["newest"]
            in_period = [
                a
                for a in self.activities
                if oldest <= a["start_date_local"][:10] <= newest
            ]
            return httpx.Response(200, json=in_period)
        if "/athlete/" in request.url.path:
            return httpx.Response(200, json=self.athlete)
        return httpx.Response(200, content=self.fit_of(request.url.path.split("/")[-2]))

    def client(self, api_key: str = "testkey", athlete_id: str = "0") -> Client:
        """A real client whose requests end up in ``handler`` instead of the network."""
        return Client(api_key, athlete_id, transport=httpx.MockTransport(self.handler))

    def fit_of(self, activity_id: str) -> bytes:
        """The file of one activity: the test's fixed one, or a ride that fits it."""
        if self.fixed_fit is not None:
            return self.fixed_fit
        starts = {a["id"]: a["start_date"] for a in self.activities}
        return (
            karoo_fit(start=datetime.fromisoformat(starts[activity_id]))
            if activity_id in starts
            else karoo_fit()
        )

    def receive_copy(self, filename: str) -> None:
        """Garmin Connect passing on the ride it was just given, named by its file."""
        activity_id = Path(filename).stem.split("_", 1)[1]
        original = next(a for a in self.activities if a["id"] == activity_id)
        (self.on_the_way if self.late else self.activities).append(
            garmin_copy(original)
        )

    def deliver(self) -> None:
        """Let the copies that were held back arrive in the activity list."""
        self.activities += self.on_the_way
        self.on_the_way = []

    @property
    def downloads(self) -> list[str]:
        """The paths of the FIT files that were fetched, in order."""
        return [r.url.path for r in self.requests if r.url.path.endswith("/file")]


class Response:
    """What garminconnect attaches to an error; only the status is read."""

    def __init__(self, status_code: int) -> None:
        """Carry just the status."""
        self.status_code = status_code


class FakeGarmin:
    """
    A Garmin Connect account that reads what it is sent, like the real one.

    ``tokens`` says what a login from the token directory does: "valid", "expired"
    or "none". ``uploads`` maps a file name to the HTTP status Garmin answers it
    with, if not 201. Two made-up codes stand for errors the library raises
    under their own class: 427 for a rate limit, 498 for a lost login.
    ``result`` replaces Garmin's usual answer to an upload. ``sends_back_to`` is
    the intervals.icu that receives a copy of every new activity, the way a
    connected account does.

    ``on_garmin`` is the account's activity list. An upload adds to it what
    Garmin would read from the file: start, device and calories. A second
    upload of a ride that is still there is refused with 409.
    """

    def __init__(
        self,
        tokens: str = "valid",
        uploads: dict[str, int] | None = None,
        login_error: Exception | None = None,
        result: dict | None = None,
        sends_back_to: FakeIntervals | None = None,
    ) -> None:
        """Start with an empty account that has seen no login and no upload."""
        self.tokens = tokens
        self.result = result
        self.sends_back_to = sends_back_to
        self.upload_status = uploads or {}
        self.login_error = login_error
        self.logins: list[tuple[str | None, str | None]] = []
        self.uploaded: list[str] = []
        self.mfa_codes: list[str] = []
        self.wants_mfa = False
        self.on_garmin: list[dict] = []
        self.deleted: list[int] = []
        self.fail_delete = False

    def api(
        self,
        email: str | None = None,
        password: str | None = None,
        prompt_mfa: Callable[[], str] | None = None,
    ) -> Self:
        """Stands in for the garminconnect.Garmin constructor."""
        self._credentials = (email, password)
        self._prompt_mfa = prompt_mfa
        return self

    def login(self, tokenstore: str) -> None:
        """Log in like the library: from the tokens, or with credentials and a code."""
        self.logins.append(self._credentials)
        if self.login_error:
            raise self.login_error
        if self._credentials == (None, None):
            if self.tokens != "valid":
                msg = "Username and password are required"
                raise GarminConnectAuthenticationError(msg)
            return
        if self.wants_mfa:
            assert self._prompt_mfa, "Garmin wants a code and there is nobody to ask"
            self.mfa_codes.append(self._prompt_mfa())
        Path(tokenstore, "garmin_tokens.json").write_text("{}")

    def upload_activity(self, path: str) -> dict:
        """Answer like the library: Garmin's reply already parsed, or an error."""
        name = Path(path).name
        status = self.upload_status.get(name, 201)
        entry = self._read(path)
        if (
            status == 201
            and entry
            and any(self._same(entry, other) for other in self.on_garmin)
        ):
            status = 409
        if status == 427:
            msg = "slow down"
            raise GarminConnectTooManyRequestsError(msg)
        if status == 498:
            msg = "token gone"
            raise GarminConnectAuthenticationError(msg)
        if status >= 400:
            error = GarminConnectConnectionError(f"API Error {status}")
            error.response = Response(status)
            raise error
        self.uploaded.append(name)
        if entry:
            self.on_garmin.append({**entry, "activityId": 1000 + len(self.uploaded)})
        if self.sends_back_to:
            self.sends_back_to.receive_copy(name)
        if self.result is not None:
            return self.result
        return {
            "detailedImportResult": {
                "successes": [{"internalId": 1000 + len(self.uploaded)}]
            }
        }

    def get_activities_by_date(self, startdate: str, enddate: str) -> list[dict]:
        """Everything on the account; the dates asked for are only remembered."""
        self.listed = (startdate, enddate)
        return list(self.on_garmin)

    def delete_activity(self, activity_id: str) -> None:
        """Remove the activity, or refuse with a server error if told to fail."""
        if self.fail_delete:
            error = GarminConnectConnectionError("API Error 500")
            error.response = Response(500)
            raise error
        self.deleted.append(int(activity_id))
        self.on_garmin = [
            a for a in self.on_garmin if a["activityId"] != int(activity_id)
        ]

    @staticmethod
    def _read(path: str) -> dict | None:
        """What Garmin takes from a file for its list, or None without a file."""
        if not Path(path).exists():
            return None
        messages, _ = Decoder(Stream.from_file(path)).read(merge_heart_rates=False)
        session = messages["session_mesgs"][0]
        return {
            "startTimeGMT": f"{session['start_time']:%Y-%m-%d %H:%M:%S}",
            "deviceId": messages["file_id_mesgs"][0]["serial_number"],
            "calories": session.get("total_calories"),
            "subSport": session.get("sub_sport"),
        }

    @staticmethod
    def _same(one: dict, other: dict) -> bool:
        return (one["startTimeGMT"], one["deviceId"]) == (
            other["startTimeGMT"],
            other["deviceId"],
        )
