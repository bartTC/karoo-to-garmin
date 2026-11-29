"""
Log in to Garmin Connect and upload activity files.

There is no official API for this. python-garminconnect speaks the protocol of
Garmin's own mobile app, which works until Garmin changes it.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from typing import Any
lazy from collections.abc import Callable, Generator
lazy from pathlib import Path

import garminconnect
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from .errors import GarminAuthError, GarminError, GarminRateLimitError

UPLOADED = "uploaded"
DUPLICATE = "duplicate"

# How far Garmin's start of an activity may lie from the start intervals.icu reports.
START_SLACK = timedelta(seconds=5)


@dataclass(frozen=True)
class Upload:
    """
    The outcome of sending one file to Garmin Connect.

    ``status`` is ``UPLOADED`` for a new activity and ``DUPLICATE`` when Garmin
    Connect already had it. Both mean the ride is there, so both count as
    done. ``activity_id`` is recorded for reference only; nothing depends on it.
    """

    status: str  # UPLOADED or DUPLICATE
    activity_id: int | None = None  # Garmin's id, when it answers with one


@dataclass(frozen=True)
class Uploaded:
    """
    An activity that is on Garmin Connect: its id there, and when it started.

    This is all that is needed to recognise a ride and to delete it. The start
    is in UTC, as Garmin lists it.
    """

    id: int
    start: datetime  # UTC


class GarminConnect:
    """
    One Garmin Connect account, logged in through tokens saved in ``token_dir``.

    This wraps python-garminconnect so the rest of the package deals with a
    handful of calls and with this package's own exceptions. ``api`` is the
    constructor of the underlying client. The tests pass a stand-in there, so
    no test ever talks to Garmin.
    """

    def __init__(
        self,
        token_dir: Path,
        api: Callable[..., garminconnect.Garmin] = garminconnect.Garmin,
    ) -> None:
        """
        Remember where the tokens live, without contacting anything.

        Creating the object neither logs in nor touches the token directory.
        Both happen in ``login()``, so a run that ends at the preview never
        reaches Garmin.
        """
        self.token_dir = token_dir
        self._api = api
        self._garmin: garminconnect.Garmin | None = None

    def login(
        self, credentials: Callable[[], tuple[str, str]], mfa_code: Callable[[], str]
    ) -> None:
        """
        Log in with the saved tokens, and ask for ``credentials`` only when they fail.

        Every password login is a request Garmin may answer with a temporary
        block, so the saved tokens always go first. ``credentials`` is a
        callable for the same reason: it is only called when a password is
        really needed, so with a working token nobody is asked for anything.
        ``mfa_code`` is called by the underlying client in the middle of a
        password login, if Garmin wants a one-time code.

        Tokens Garmin no longer accepts lead to a fresh password login. A rate
        limit does not: it is raised as ``GarminRateLimitError`` straight away,
        because another attempt would only prolong the block.

        The token directory is created for the owner only. What is in it gives
        access to the account without a password.
        """
        self.token_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if any(self.token_dir.glob("*.json")):
            try:
                self._garmin = self._connect(None, None, mfa_code)
            except GarminAuthError:
                pass  # expired or revoked: fall through to a fresh login
            else:
                return
        email, password = credentials()
        self._garmin = self._connect(email, password, mfa_code)

    def upload(self, path: Path) -> Upload:
        """
        Upload one FIT file and say whether Garmin Connect took it as new.

        An activity Garmin already has is answered with HTTP 409. That is
        reported as ``DUPLICATE`` and not raised: the ride is where it should
        be, whoever put it there.

        Everything else Garmin refuses raises ``GarminError``, or its subclasses
        for a rate limit and for a login that stopped working mid-run. Calling
        this before ``login()`` raises ``GarminError`` as well.

        python-garminconnect also has ``import_activity``, described as an
        upload Garmin does not pass on to connected services. It was tried here
        to keep the ride from coming back to intervals.icu, and Garmin passed
        it on all the same, so the plain upload stays.
        """
        garmin = self._session()
        try:
            result = garmin.upload_activity(str(path))
        except GarminConnectTooManyRequestsError as exc:
            msg = f"Garmin Connect is rate limiting uploads: {exc}"
            raise GarminRateLimitError(msg) from exc
        except GarminConnectAuthenticationError as exc:
            msg = f"Garmin Connect rejected the login during the upload: {exc}"
            raise GarminAuthError(msg) from exc
        except GarminConnectConnectionError as exc:
            status = getattr(exc.response, "status_code", None)
            if status == HTTPStatus.CONFLICT:
                return Upload(DUPLICATE)
            if status == HTTPStatus.TOO_MANY_REQUESTS:
                msg = f"Garmin Connect is rate limiting uploads: {exc}"
                raise GarminRateLimitError(msg) from exc
            if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                msg = f"Garmin Connect rejected the login during the upload: {exc}"
                raise GarminAuthError(msg) from exc
            msg = f"Garmin Connect refused {path.name}: {exc}"
            raise GarminError(msg) from exc
        return Upload(UPLOADED, _activity_id(result))

    def uploads(self, since: date, until: date, unit_id: int) -> list[Uploaded]:
        """
        The activities in the period that Garmin attributes to the device ``unit_id``.

        These are the candidates for ``find_upload()``: everything this tool
        can have put there, plus whatever the real device recorded itself in
        those days. Activities from other devices are left out here already,
        so nothing recorded on a watch can ever be picked for deletion.

        The period is widened by a day on both sides. Garmin files an activity
        under its local date, which near midnight is not the date the ride has
        in intervals.icu.
        """
        day = timedelta(days=1)
        with _translated("Could not read the activities from Garmin Connect"):
            listed = self._session().get_activities_by_date(
                (since - day).isoformat(), (until + day).isoformat()
            )
        return [
            Uploaded(
                id=a["activityId"],
                start=datetime.fromisoformat(a["startTimeGMT"]).replace(tzinfo=UTC),
            )
            for a in listed
            if a.get("deviceId") == unit_id
        ]

    def delete(self, activity_id: int) -> None:
        """
        Delete one activity from Garmin Connect for good.

        Garmin has no bin to bring it back from, and whatever was edited on
        the activity over there, such as its name, notes or gear, goes with it.
        """
        with _translated(f"Garmin Connect did not delete activity {activity_id}"):
            self._session().delete_activity(str(activity_id))

    def _session(self) -> garminconnect.Garmin:
        """
        The logged-in client, or ``GarminError`` when ``login()`` was not called yet.

        Every call that needs Garmin goes through here, so using the object
        too early fails with a message that says why, and not with an
        attribute error on None.
        """
        if self._garmin is None:
            msg = "Not logged in to Garmin Connect."
            raise GarminError(msg)
        return self._garmin

    def _connect(
        self, email: str | None, password: str | None, mfa_code: Callable[[], str]
    ) -> garminconnect.Garmin:
        """
        Run one login attempt and translate its failures into this package's errors.

        Without email and password, python-garminconnect logs in from the
        token directory alone and reports missing or unusable tokens as an
        authentication error. With them it does a full login, calls
        ``mfa_code`` if Garmin asks for a one-time code, and writes fresh tokens
        to the directory.
        """
        garmin = self._api(email, password, prompt_mfa=mfa_code)
        try:
            garmin.login(tokenstore=str(self.token_dir))
        except GarminConnectTooManyRequestsError as exc:
            msg = (
                f"Garmin Connect is rate limiting logins ({exc}). "
                "Wait a few hours before trying again."
            )
            raise GarminRateLimitError(msg) from exc
        except GarminConnectAuthenticationError as exc:
            msg = f"Garmin Connect login failed: {exc}"
            raise GarminAuthError(msg) from exc
        except GarminConnectConnectionError as exc:
            msg = f"Could not reach Garmin Connect: {exc}"
            raise GarminError(msg) from exc
        return garmin


def find_upload(uploads: list[Uploaded], start: datetime) -> Uploaded | None:
    """
    The one of ``uploads`` that is the ride which started at ``start``, or None.

    Garmin dates an activity by the start the file's session gives, which on a
    Karoo lies a second or two before the first recorded point, the moment
    intervals.icu goes by. So the two are compared with a few seconds of
    slack, not for equality.

    Two candidates that close together cannot be told apart, e.g. when the
    real device recorded the same ride alongside the Karoo. Guessing could
    delete the wrong one, so that raises ``GarminError`` and nothing is picked.
    """
    near = [upload for upload in uploads if abs(upload.start - start) <= START_SLACK]
    if len(near) > 1:
        msg = (
            f"Garmin Connect has {len(near)} activities from this device starting "
            f"around {start:%Y-%m-%d %H:%M:%S} UTC. "
            "Delete the one to replace by hand, then run again."
        )
        raise GarminError(msg)
    return near[0] if near else None


@contextmanager
def _translated(what: str) -> Generator[None]:
    """
    Turn python-garminconnect's errors in the block into this package's own.

    Each message starts with ``what``, which says what was being attempted.

    It wraps the calls that only read or delete. Their three kinds of failure,
    a rate limit, a lost login and everything else, need no handling of their
    own beyond a message that says what was being attempted.
    """
    try:
        yield
    except GarminConnectTooManyRequestsError as exc:
        msg = f"{what}: Garmin Connect is rate limiting requests ({exc})."
        raise GarminRateLimitError(msg) from exc
    except GarminConnectAuthenticationError as exc:
        msg = f"{what}: the login is no longer accepted ({exc})."
        raise GarminAuthError(msg) from exc
    except GarminConnectConnectionError as exc:
        msg = f"{what}: {exc}"
        raise GarminError(msg) from exc


def _activity_id(result: dict[str, Any] | None) -> int | None:
    """
    Garmin's id for the new activity, if the answer carries one.

    python-garminconnect returns Garmin's answer already parsed. It is read as
    the import result Garmin's upload endpoint is known for. Garmin can also
    accept a file and process it afterwards, and then names no activity yet.
    A missing id is therefore normal and returned as None, never treated as a
    failed upload.
    """
    report = (result or {}).get("detailedImportResult") or {}
    successes = report.get("successes") or [{}]
    return successes[0].get("internalId")
