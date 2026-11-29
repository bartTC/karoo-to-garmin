from datetime import UTC, date, datetime, timedelta

import pytest
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from karoo_to_garmin.errors import (
    GarminAuthError,
    GarminError,
    GarminRateLimitError,
)
from karoo_to_garmin.garmin import (
    DUPLICATE,
    UPLOADED,
    GarminConnect,
    Upload,
    Uploaded,
    _activity_id,
    find_upload,
)
from tests.helpers import FakeGarmin

LOGIN = ("me@example.com", "hunter2")


def never():
    msg = "must not be asked"
    raise AssertionError(msg)


def connect(tmp_path, fake, saved_tokens=False) -> GarminConnect:
    token_dir = tmp_path / "tokens"
    if saved_tokens:
        token_dir.mkdir()
        (token_dir / "garmin_tokens.json").write_text("{}")
    return GarminConnect(token_dir, api=fake.api)


def test_saved_tokens_log_in_without_asking_for_anything(tmp_path):
    fake = FakeGarmin(tokens="valid")
    connect(tmp_path, fake, saved_tokens=True).login(never, never)
    assert fake.logins == [(None, None)]


def test_first_login_asks_for_credentials_and_saves_tokens(tmp_path):
    fake = FakeGarmin(tokens="none")
    garmin = connect(tmp_path, fake)
    garmin.login(lambda: LOGIN, never)
    # No token file, so no pointless attempt without credentials.
    assert fake.logins == [LOGIN]
    assert (tmp_path / "tokens" / "garmin_tokens.json").exists()
    assert (tmp_path / "tokens").stat().st_mode & 0o777 == 0o700


def test_expired_tokens_fall_back_to_credentials(tmp_path):
    fake = FakeGarmin(tokens="expired")
    connect(tmp_path, fake, saved_tokens=True).login(lambda: LOGIN, never)
    assert fake.logins == [(None, None), LOGIN]


def test_one_time_code_is_asked_for_when_garmin_wants_it(tmp_path):
    fake = FakeGarmin(tokens="none")
    fake.wants_mfa = True
    connect(tmp_path, fake).login(lambda: LOGIN, lambda: "123456")
    assert fake.mfa_codes == ["123456"]


def test_wrong_password_is_an_auth_error(tmp_path):
    fake = FakeGarmin(
        tokens="none", login_error=GarminConnectAuthenticationError("401 Unauthorized")
    )
    with pytest.raises(GarminAuthError, match="login failed: 401 Unauthorized"):
        connect(tmp_path, fake).login(lambda: LOGIN, never)


def test_rate_limited_login_is_not_retried_with_credentials(tmp_path):
    fake = FakeGarmin(login_error=GarminConnectTooManyRequestsError("429"))
    with pytest.raises(GarminRateLimitError, match="Wait a few hours"):
        connect(tmp_path, fake, saved_tokens=True).login(never, never)
    assert len(fake.logins) == 1


def test_unreachable_garmin_is_a_garmin_error(tmp_path):
    fake = FakeGarmin(
        tokens="none", login_error=GarminConnectConnectionError("timeout")
    )
    with pytest.raises(GarminError, match="Could not reach Garmin Connect: timeout"):
        connect(tmp_path, fake).login(lambda: LOGIN, never)


def logged_in(tmp_path, **kw) -> tuple[GarminConnect, FakeGarmin]:
    fake = FakeGarmin(**kw)
    garmin = connect(tmp_path, fake, saved_tokens=True)
    garmin.login(never, never)
    return garmin, fake


def test_upload_returns_garmins_activity_id(tmp_path):
    garmin, fake = logged_in(tmp_path)
    assert garmin.upload(tmp_path / "a.fit") == Upload(UPLOADED, 1001)
    assert fake.uploaded == ["a.fit"]


def test_upload_of_a_ride_garmin_already_has_is_a_duplicate_not_an_error(tmp_path):
    garmin, _ = logged_in(tmp_path, uploads={"a.fit": 409})
    assert garmin.upload(tmp_path / "a.fit") == Upload(DUPLICATE)


@pytest.mark.parametrize(
    ("status", "error", "message"),
    [
        (427, GarminRateLimitError, "rate limiting uploads"),
        (429, GarminRateLimitError, "rate limiting uploads"),
        (498, GarminAuthError, "rejected the login during the upload"),
        (401, GarminAuthError, "rejected the login during the upload"),
        (403, GarminAuthError, "rejected the login during the upload"),
        (400, GarminError, "refused a.fit: API Error 400"),
    ],
)
def test_upload_errors(tmp_path, status, error, message):
    garmin, _ = logged_in(tmp_path, uploads={"a.fit": status})
    with pytest.raises(error, match=message):
        garmin.upload(tmp_path / "a.fit")


def test_refusal_without_a_response_is_a_plain_garmin_error(tmp_path):
    garmin, fake = logged_in(tmp_path)

    def unreadable(path):
        msg = "Failed to read file a.fit: gone"
        raise GarminConnectConnectionError(msg)

    fake.upload_activity = unreadable
    with pytest.raises(GarminError, match=r"refused a\.fit: Failed to read file"):
        garmin.upload(tmp_path / "a.fit")


def test_upload_before_login_is_refused(tmp_path):
    with pytest.raises(GarminError, match="Not logged in"):
        GarminConnect(tmp_path / "tokens").upload(tmp_path / "a.fit")


@pytest.mark.parametrize(
    "answer", [{"detailedImportResult": {"successes": []}}, {}, None]
)
def test_an_answer_without_an_id_is_still_an_upload(tmp_path, answer):
    # Garmin accepts some files first and processes them later.
    assert _activity_id(answer) is None
    garmin, _ = logged_in(tmp_path, result={"detailedImportResult": {"successes": []}})
    assert garmin.upload(tmp_path / "a.fit") == Upload(UPLOADED)


# --- Finding and deleting what is on Garmin Connect ----------------------------

UNIT = 3000000001
RIDE_START = datetime(2026, 10, 3, 9, 30, 0, tzinfo=UTC)
OCTOBER = (date(2026, 10, 1), date(2026, 10, 3))


def listed(activity_id: int, start: str, device: int = UNIT) -> dict:
    return {"activityId": activity_id, "startTimeGMT": start, "deviceId": device}


def test_uploads_are_this_devices_activities_with_their_start_in_utc(tmp_path):
    garmin, fake = logged_in(tmp_path)
    fake.on_garmin = [
        listed(11, "2026-10-03 09:29:59"),
        listed(12, "2026-10-02 10:20:00", device=3999999999),  # recorded on a watch
        listed(13, "2026-10-01 15:39:59"),
    ]
    assert garmin.uploads(*OCTOBER, UNIT) == [
        Uploaded(11, datetime(2026, 10, 3, 9, 29, 59, tzinfo=UTC)),
        Uploaded(13, datetime(2026, 10, 1, 15, 39, 59, tzinfo=UTC)),
    ]
    # A day more on both sides, for rides around midnight.
    assert fake.listed == ("2026-09-30", "2026-10-04")


@pytest.mark.parametrize("seconds", [0, 1, 2, 5])
def test_find_upload_allows_for_the_karoos_early_session_start(seconds):
    upload = Uploaded(11, RIDE_START - timedelta(seconds=seconds))
    assert (
        find_upload([upload, Uploaded(12, RIDE_START.replace(hour=15))], RIDE_START)
        == upload
    )


def test_find_upload_finds_nothing_when_the_ride_is_not_there():
    assert find_upload([Uploaded(11, RIDE_START.replace(second=6))], RIDE_START) is None
    assert find_upload([], RIDE_START) is None


def test_find_upload_refuses_to_guess_between_two_candidates():
    twins = [Uploaded(11, RIDE_START), Uploaded(12, RIDE_START.replace(second=2))]
    with pytest.raises(
        GarminError,
        match="has 2 activities from this device starting around 2026-10-03 09:30:00",
    ):
        find_upload(twins, RIDE_START)


def test_delete_removes_exactly_that_activity(tmp_path):
    garmin, fake = logged_in(tmp_path)
    fake.on_garmin = [
        listed(11, "2026-10-03 09:29:59"),
        listed(13, "2026-10-01 15:39:59"),
    ]
    garmin.delete(11)
    assert fake.deleted == [11]
    assert [a["activityId"] for a in fake.on_garmin] == [13]


def test_failed_delete_is_a_garmin_error(tmp_path):
    garmin, fake = logged_in(tmp_path)
    fake.fail_delete = True
    with pytest.raises(GarminError, match="did not delete activity 11: API Error 500"):
        garmin.delete(11)


@pytest.mark.parametrize(
    ("raised", "error", "message"),
    [
        (
            GarminConnectTooManyRequestsError("429"),
            GarminRateLimitError,
            "rate limiting requests",
        ),
        (
            GarminConnectAuthenticationError("401"),
            GarminAuthError,
            "login is no longer accepted",
        ),
        (
            GarminConnectConnectionError("timeout"),
            GarminError,
            "Could not read the activities from Garmin Connect: timeout",
        ),
    ],
)
def test_listing_errors_are_translated(tmp_path, raised, error, message):
    garmin, fake = logged_in(tmp_path)

    def fail(startdate: str, enddate: str) -> list[dict]:
        raise raised

    fake.get_activities_by_date = fail
    with pytest.raises(error, match=message):
        garmin.uploads(*OCTOBER, UNIT)


def test_listing_and_deleting_need_a_login(tmp_path):
    garmin = GarminConnect(tmp_path / "tokens")
    with pytest.raises(GarminError, match="Not logged in"):
        garmin.uploads(*OCTOBER, UNIT)
    with pytest.raises(GarminError, match="Not logged in"):
        garmin.delete(11)
