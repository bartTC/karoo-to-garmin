"""
A small intervals.icu client: the rides a Karoo recorded, and their FIT files.

Only the four calls this tool needs are here. intervals.icu is the source
because the Karoo already delivers every ride there, and because it keeps each
file exactly as the device wrote it.
"""

import gzip
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx

from . import __version__
from .errors import IntervalsAuthError, IntervalsError

BASE = "https://intervals.icu/api/v1"

# intervals.icu reports the recording device as e.g. "HAMMERHEAD Karoo".
KAROO = "karoo"
# The ``source`` of an activity that Garmin Connect delivered.
GARMIN_CONNECT = "GARMIN_CONNECT"

# intervals.icu activity types and the FIT sub sport that says the same. A plain
# "Ride" says nothing about bike or surface, so it has no entry.
SUB_SPORTS = {
    "GravelRide": "gravel_cycling",
    "MountainBikeRide": "mountain",
    "Cyclocross": "cyclocross",
    "TrackRide": "track_cycling",
    "VirtualRide": "virtual_activity",
    "EBikeRide": "e_bike_fitness",
    "EMountainBikeRide": "e_bike_mountain",
}
INDOOR = "indoor_cycling"


@dataclass(frozen=True)
class Activity:
    """
    One activity from intervals.icu, reduced to what this tool reads of it.

    The answer of the API is turned into these right where it arrives, so
    nothing past the client handles its raw entries. Most activities here are
    rides, but the list a period returns holds everything in it: the runs a
    watch recorded just as well, which is why this is not called a ride.

    ``start`` is local time without a zone, as intervals.icu reports it in
    ``start_date_local``: the time the rider saw on the day, wherever that was.
    It is shown, used for naming, and compared with other activities of the
    same list. ``start_utc`` is the same moment as Garmin Connect tells it, and
    is what an activity over there is matched by.

    ``device`` and ``source`` say where the activity came from: the name of the
    recording device as intervals.icu read it from the file, and the service
    that delivered it.

    ``calories``, ``work`` and ``sub_sport`` are what intervals.icu knows about
    the activity and a Karoo's file does not say. Each is None when
    intervals.icu has nothing, e.g. no calories for a ride without power.
    """

    id: str
    start: datetime  # local time, as the rider saw it
    name: str
    type: str
    distance: float  # metres
    moving_time: int  # seconds
    device: str = ""  # e.g. "HAMMERHEAD Karoo"
    source: str = ""  # e.g. "GARMIN_CONNECT"
    start_utc: datetime | None = None
    calories: int | None = None  # kcal
    work: int | None = None  # joules
    sub_sport: str | None = None  # name in the FIT profile, e.g. "gravel_cycling"

    @property
    def from_karoo(self) -> bool:
        """
        Whether a Karoo recorded this, going by the device name in its file.

        intervals.icu reports the device as e.g. "HAMMERHEAD Karoo", so the
        check is for the word and not for the whole name.
        """
        return KAROO in self.device.lower()

    @property
    def from_garmin(self) -> bool:
        """
        Whether Garmin Connect delivered this to intervals.icu.

        This is about the route the activity took, not about the device. A
        Karoo ride that was uploaded to Garmin comes back with this source.
        """
        return self.source == GARMIN_CONNECT

    @property
    def filename(self) -> str:
        """
        The name both the original and the rewritten file are stored under.

        The date goes first so a directory listing is in riding order. The
        intervals.icu id makes the name unique, since two rides can start on
        the same day, and leads back from a file to its activity.
        """
        return f"{self.start:%Y-%m-%d}_{self.id}.fit"


class Client:
    """
    intervals.icu API access for one athlete.

    The API key is sent as HTTP Basic with the literal username ``API_KEY``.
    Athlete id ``0`` means "whoever the key belongs to", so the id only has to
    be given by someone whose key can see more than one athlete.

    ``transport`` exists for the tests, which answer the requests themselves
    instead of sending them to the network.
    """

    def __init__(
        self,
        api_key: str,
        athlete_id: str = "0",
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """
        Set up the HTTP client with the key and a name for this tool.

        No request is sent here. The client names itself in the User-Agent,
        because without one every call is answered with HTTP 403.
        """
        self.athlete_id = athlete_id
        self.http = httpx.Client(
            base_url=BASE,
            auth=("API_KEY", api_key),
            # intervals.icu sits behind Cloudflare, which turns away clients
            # that do not name themselves.
            headers={"User-Agent": f"karoo-to-garmin/{__version__}"},
            timeout=timeout,
            transport=transport,
        )

    def activities(self, oldest: date, newest: date) -> list[Activity]:
        """
        Every activity between the two dates (inclusive), in intervals.icu's order.

        ``karoo_rides()`` and ``garmin_copies()`` both read this one list, so
        finding the rides and finding the copies Garmin sent back costs a
        single request.
        """
        listed = self._send(
            "GET",
            f"/athlete/{self.athlete_id}/activities",
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ).json()
        return [_activity(entry) for entry in listed]

    def original_file(self, activity_id: str) -> bytes:
        """
        The FIT file exactly as the Karoo sent it to intervals.icu.

        The stored original is fetched, not a file intervals.icu would build
        from its own processed data, so Garmin Connect gets what the device
        recorded. The download may arrive gzipped; it is unpacked here, so the
        caller always holds plain FIT bytes.
        """
        data = self._send("GET", f"/activity/{activity_id}/file").content
        # intervals.icu stores originals gzipped and may hand them back that way.
        return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data

    def garmin_delivers_rides(self) -> bool:
        """
        Whether this account takes rides from Garmin Connect, so uploads come back.

        intervals.icu keeps the answer in the athlete's settings: whether
        activities are synced from Garmin at all, and optionally a list of the
        activity types that are. Without the sync, or with a list that holds no
        kind of ride, nothing comes back and there is nothing to wait for.

        A wrong yes costs a minute of waiting. A wrong no costs nothing
        lasting either, because every run looks for copies in the activity
        list regardless of what this says.
        """
        athlete = self._send("GET", f"/athlete/{self.athlete_id}").json()
        if not athlete.get("icu_garmin_sync_activities"):
            return False
        types = athlete.get("garmin_sync_activity_types")
        # No list means every type. Otherwise any cycling type counts: Ride,
        # GravelRide, VirtualRide and so on.
        return types is None or any("Ride" in activity_type for activity_type in types)

    def delete_activity(self, activity_id: str) -> None:
        """
        Delete one activity from intervals.icu for good.

        There is no undo. The only caller passes ids that ``garmin_copies()``
        picked, which is where the decision what may be deleted is made.
        """
        self._send("DELETE", f"/activity/{activity_id}")

    def _send(
        self, method: str, path: str, params: dict[str, str] | None = None
    ) -> httpx.Response:
        """
        Send one request and turn every failure into an ``IntervalsError``.

        A rejected key (401, 403) becomes ``IntervalsAuthError``. Any other
        error status becomes an ``IntervalsError`` with the start of the answer
        in its message, and a request that never got an answer one without a
        status code. Callers therefore only ever see a usable response.
        """
        try:
            resp = self.http.request(method, path, params=params)
        except httpx.HTTPError as exc:
            msg = f"Could not reach intervals.icu: {exc}"
            raise IntervalsError(msg) from exc
        if resp.status_code in (401, 403):
            msg = f"intervals.icu rejected the credentials (HTTP {resp.status_code})."
            raise IntervalsAuthError(msg, resp.status_code)
        if resp.is_error:
            msg = f"HTTP {resp.status_code} on {method} {path}: {resp.text[:300]}"
            raise IntervalsError(msg, resp.status_code)
        return resp


def _activity(entry: dict) -> Activity:
    """
    One entry of intervals.icu's activity list as an ``Activity``, blanks filled in.

    Only the id and the local start are taken for granted. Every other field
    may be missing or null in the answer and becomes an empty value here. A
    zero for calories or work counts as unknown, since no ride has none.
    """
    start_utc = entry.get("start_date")
    return Activity(
        id=entry["id"],
        start=datetime.fromisoformat(entry["start_date_local"]),
        name=entry.get("name") or "",
        type=entry.get("type") or "",
        distance=entry.get("distance") or 0.0,
        moving_time=entry.get("moving_time") or 0,
        device=entry.get("device_name") or "",
        source=entry.get("source") or "",
        start_utc=datetime.fromisoformat(start_utc).astimezone(UTC)
        if start_utc
        else None,
        calories=entry.get("calories") or None,
        work=entry.get("icu_joules") or None,
        # The activity type is the rider's own word for the ride and wins.
        # Failing that, a session on the trainer is at least known to be indoors.
        sub_sport=SUB_SPORTS.get(entry.get("type"))
        or (INDOOR if entry.get("trainer") else None),
    )


def karoo_rides(activities: list[Activity]) -> list[Activity]:
    """
    Return the activities a Karoo recorded, oldest first.

    A Karoo ride is recognised by the device name intervals.icu read from its
    file. Activities from Garmin devices are left out on purpose: they reached
    Garmin Connect on their own, and uploading them again would duplicate
    them. Activities without a device name, such as manual entries, are left
    out as well, since there is no file to send.

    The order matters to the caller, which uploads the rides in the order they
    were ridden.
    """
    return sorted((a for a in activities if a.from_karoo), key=lambda a: a.start)


def garmin_copies(activities: list[Activity]) -> list[Activity]:
    """
    The copies of Karoo rides that Garmin Connect sent back to intervals.icu.

    Garmin passes every new activity on to the services connected to the
    account, intervals.icu among them, within seconds. A Karoo ride uploaded
    to Garmin therefore comes back as a second activity, and intervals.icu
    counts its training load twice. Neither side offers a way to stop that for
    some activities only, so the copy is found here and deleted afterwards.

    An activity counts as such a copy only when it came from Garmin Connect
    and starts in the very same second as a Karoo ride in the same list. The
    rewritten file keeps the Karoo's timestamps, so its copy matches exactly,
    while an activity a Garmin device recorded itself never does. The ride it
    is matched against is the Karoo original, which is still in the list, so
    this can never pick the only version of a ride.

    Whether this tool did the upload plays no part. The list alone decides,
    so a copy is also found when Garmin delivers it hours late, when the
    record of uploads was lost, or when the ride was put on Garmin by hand.
    """
    starts = {ride.start for ride in activities if ride.from_karoo}
    copies = (a for a in activities if a.from_garmin and a.start in starts)
    return sorted(copies, key=lambda a: a.start)
