"""A small intervals.icu client: the rides a Karoo recorded, and their original FIT files.

Only the four calls this tool needs are here. intervals.icu is the source
because the Karoo already delivers every ride there, and because it keeps each
file exactly as the device wrote it.
"""

from __future__ import annotations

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
class Ride:
    """One activity from intervals.icu, reduced to what the preview and the file names need.

    ``start`` is local time without a zone, as intervals.icu reports it in
    ``start_date_local``: the time the rider saw on the day, wherever that was.
    It is shown, used for naming, and compared with other activities of the
    same list. ``start_utc`` is the same moment as Garmin Connect tells it, and
    is what an activity over there is matched by.

    ``calories``, ``work`` and ``sub_sport`` are what intervals.icu knows about
    the ride and the Karoo's file does not say. Each is None when intervals.icu
    has nothing, e.g. no calories for a ride without power.
    """

    id: str
    start: datetime  # local time, as the rider saw it
    name: str
    type: str
    distance: float  # metres
    moving_time: int  # seconds
    start_utc: datetime | None = None
    calories: int | None = None  # kcal
    work: int | None = None  # joules
    sub_sport: str | None = None  # name in the FIT profile, e.g. "gravel_cycling"

    @property
    def filename(self) -> str:
        """The name both the original and the rewritten file are stored under.

        The date goes first so a directory listing is in riding order. The
        intervals.icu id makes the name unique, since two rides can start on
        the same day, and leads back from a file to its activity.
        """
        return f"{self.start:%Y-%m-%d}_{self.id}.fit"


class Client:
    """intervals.icu API access for one athlete.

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

    def activities(self, oldest: date, newest: date) -> list[dict]:
        """Every activity between the two dates (inclusive), as intervals.icu lists them.

        The entries are returned raw. ``karoo_rides()`` and ``garmin_copies()``
        both read this one list, so finding the rides and finding the copies
        Garmin sent back costs a single request.
        """
        return self._send(
            "GET",
            f"/athlete/{self.athlete_id}/activities",
            params={"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        ).json()

    def original_file(self, activity_id: str) -> bytes:
        """The FIT file exactly as the Karoo sent it to intervals.icu.

        The stored original is fetched, not a file intervals.icu would build
        from its own processed data, so Garmin Connect gets what the device
        recorded. The download may arrive gzipped; it is unpacked here, so the
        caller always holds plain FIT bytes.
        """
        data = self._send("GET", f"/activity/{activity_id}/file").content
        # intervals.icu stores originals gzipped and may hand them back that way.
        return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data

    def garmin_delivers_rides(self) -> bool:
        """Whether this account takes rides from Garmin Connect, so that an upload comes back as a copy.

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
        # No list means every type. Otherwise any cycling type counts: Ride, GravelRide, VirtualRide, …
        return types is None or any("Ride" in activity_type for activity_type in types)

    def delete_activity(self, activity_id: str) -> None:
        """Delete one activity from intervals.icu for good.

        There is no undo. The only caller passes ids that ``garmin_copies()``
        picked, which is where the decision what may be deleted is made.
        """
        self._send("DELETE", f"/activity/{activity_id}")

    def _send(self, method: str, path: str, **kw) -> httpx.Response:
        """Send one request and turn every failure into an ``IntervalsError``.

        A rejected key (401, 403) becomes ``IntervalsAuthError``. Any other
        error status becomes an ``IntervalsError`` with the start of the answer
        in its message, and a request that never got an answer one without a
        status code. Callers therefore only ever see a usable response.
        """
        try:
            resp = self.http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise IntervalsError(f"Could not reach intervals.icu: {exc}") from exc
        if resp.status_code in (401, 403):
            raise IntervalsAuthError(
                f"intervals.icu rejected the credentials (HTTP {resp.status_code}).", resp.status_code
            )
        if resp.is_error:
            raise IntervalsError(f"HTTP {resp.status_code} on {method} {path}: {resp.text[:300]}", resp.status_code)
        return resp


def _ride(activity: dict) -> Ride:
    """One entry of the activity list as a ``Ride``, with blanks for what intervals.icu left out."""
    start_utc = activity.get("start_date")
    return Ride(
        id=activity["id"],
        start=datetime.fromisoformat(activity["start_date_local"]),
        name=activity.get("name") or "",
        type=activity.get("type") or "",
        distance=activity.get("distance") or 0.0,
        moving_time=activity.get("moving_time") or 0,
        start_utc=datetime.fromisoformat(start_utc).astimezone(UTC) if start_utc else None,
        calories=activity.get("calories") or None,
        work=activity.get("icu_joules") or None,
        # The activity type is the rider's own word for the ride and wins.
        # Failing that, a session on the trainer is at least known to be indoors.
        sub_sport=SUB_SPORTS.get(activity.get("type")) or (INDOOR if activity.get("trainer") else None),
    )


def karoo_rides(activities: list[dict]) -> list[Ride]:
    """The activities a Karoo recorded, oldest first.

    A Karoo ride is recognised by the device name intervals.icu read from its
    file. Activities from Garmin devices are left out on purpose: they reached
    Garmin Connect on their own, and uploading them again would duplicate
    them. Activities without a device name, such as manual entries, are left
    out as well, since there is no file to send.

    The order matters to the caller, which uploads the rides in the order they
    were ridden.
    """
    rides = [_ride(a) for a in activities if KAROO in (a.get("device_name") or "").lower()]
    return sorted(rides, key=lambda r: r.start)


def garmin_copies(activities: list[dict]) -> list[Ride]:
    """The copies of Karoo rides that Garmin Connect sent back to intervals.icu.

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
    starts = {ride.start for ride in karoo_rides(activities)}
    copies = [_ride(a) for a in activities if a.get("source") == GARMIN_CONNECT]
    return sorted((c for c in copies if c.start in starts), key=lambda r: r.start)
