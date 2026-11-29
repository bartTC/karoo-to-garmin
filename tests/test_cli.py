"""End-to-end through main(), against a fake intervals.icu and a fake Garmin Connect."""

import json
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from karoo_to_garmin import cli, fit
from karoo_to_garmin.garmin import GarminConnect
from tests.helpers import EDGE, FakeGarmin, FakeIntervals, activity, garmin_copy

RIDES = [
    activity("i1", "2026-10-01T15:40:00", name="Endurance ride"),
    activity(
        "i2", "2026-10-02T10:20:00", name="Trail run", device="Garmin Forerunner 965"
    ),
    activity("i3", "2026-10-03T09:30:00", name="Lunch ride"),
]
FILES = ["2026-10-01_i1.fit", "2026-10-03_i3.fit"]


@pytest.fixture
def run(monkeypatch, capsys):
    """Run main() with the given argv against the fakes; return output and exit code."""

    def go(
        site,
        garmin=None,
        *argv,
        tty=False,
        confirm=None,
        unit_id=str(EDGE.unit_id),
        key="k",
        env=None,
    ):
        garmin = garmin or FakeGarmin(tokens="none")
        monkeypatch.setattr(cli, "Client", site.client)
        monkeypatch.setattr(
            cli,
            "GarminConnect",
            # The fake is not the real client's type; it only answers like one.
            lambda token_dir: GarminConnect(token_dir, api=cast("Any", garmin.api)),
        )
        monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: tty, raising=False)
        if confirm is not None:
            monkeypatch.setattr(cli.Confirm, "ask", lambda *a, **kw: confirm)
        for name, value in {
            "GARMIN_UNIT_ID": unit_id,
            "INTERVALS_ICU_API_KEY": key,
            **(env or {}),
        }.items():
            if value:
                monkeypatch.setenv(name, value)
        monkeypatch.setattr(cli.sys, "argv", ["karoo-to-garmin", *argv])
        code = 0
        try:
            cli.main()
        except SystemExit as exc:
            code = exc.code
        return capsys.readouterr().out, code

    return go


WITH_LOGIN = {"GARMIN_EMAIL": "me@example.com", "GARMIN_PASSWORD": "hunter2"}


def record() -> dict:
    path = Path("fit/uploaded.json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_dry_run_rewrites_the_karoo_rides_but_never_contacts_garmin(run):
    site, garmin = FakeIntervals(RIDES), FakeGarmin()
    out, code = run(site, garmin, "--dry-run")
    assert code == 0
    assert "Endurance ride" in out
    assert "Lunch ride" in out
    assert "Trail run" not in out
    assert "2 to upload · 0 already uploaded" in out
    assert "Recorded as: Garmin Edge 1050 · unit 3000000001" in out
    assert "nothing uploaded and nothing deleted" in out
    assert sorted(p.name for p in Path("fit/garmin").iterdir()) == FILES
    assert garmin.logins == []
    assert garmin.uploaded == []
    assert record() == {}


def test_yes_uploads_the_karoo_rides_oldest_first_and_records_them(run):
    site, garmin = FakeIntervals(RIDES), FakeGarmin(tokens="none")
    out, code = run(site, garmin, "--yes", env=WITH_LOGIN)
    assert code == 0
    assert garmin.uploaded == FILES
    assert garmin.logins == [("me@example.com", "hunter2")]
    assert "2 rides on Garmin Connect" in out
    # Nothing came back from Garmin in this test, and the run from the Garmin
    # watch is not a copy.
    assert site.deleted == []
    assert "2 copies not back from Garmin Connect yet" in out
    assert set(record()) == {"i1", "i3"}
    assert record()["i3"]["garmin_activity_id"] == 1002


def test_uploaded_file_carries_the_configured_device(run):
    site = FakeIntervals(RIDES)
    run(
        site,
        None,
        "--yes",
        env={
            **WITH_LOGIN,
            "GARMIN_PRODUCT_ID": "3122",
            "GARMIN_SOFTWARE_VERSION": "950",
        },
    )
    [file_id] = fit._decode(Path("fit/garmin") / FILES[0])["file_id_mesgs"]
    assert (file_id["product"], file_id["serial_number"]) == (3122, EDGE.unit_id)


def test_second_run_has_nothing_to_do_and_fetches_no_files(run):
    site = FakeIntervals(RIDES)
    run(site, None, "--yes", env=WITH_LOGIN)
    downloads = len(site.downloads)
    garmin = FakeGarmin()
    out, _ = run(site, garmin, "--yes")
    assert "All 2 Karoo rides are on Garmin Connect, nothing to do" in out
    assert len(site.downloads) == downloads
    assert garmin.logins == []


def test_only_new_rides_are_uploaded_and_cached_files_are_reused(run):
    site = FakeIntervals(RIDES[:2])
    run(site, None, "--yes", env=WITH_LOGIN)
    site.activities = RIDES
    garmin = FakeGarmin(tokens="valid")
    out, _ = run(site, garmin, "--yes")
    assert "1 to upload · 1 already uploaded" in out
    assert garmin.uploaded == ["2026-10-03_i3.fit"]
    # The first run left tokens behind, so no credentials are needed any more.
    assert garmin.logins == [(None, None)]


def test_ride_garmin_already_has_is_recorded_as_done(run):
    garmin = FakeGarmin(tokens="none", uploads={FILES[1]: 409})
    out, code = run(FakeIntervals(RIDES), garmin, "--yes", env=WITH_LOGIN)
    assert code == 0
    assert "was already there" in out
    assert record()["i3"]["status"] == "duplicate"


def test_no_karoo_rides_in_the_period(run):
    out, _ = run(FakeIntervals([RIDES[1]]), None, "--yes")
    assert "No Karoo rides in this period, nothing to do" in out


def test_period_defaults_to_the_last_90_days_and_follows_the_flags(run):
    site = FakeIntervals([])
    run(site, None, "--since", "2026-09-01", "--until", "2026-09-30")
    assert dict(site.requests[-1].url.params) == {
        "oldest": "2026-09-01",
        "newest": "2026-09-30",
    }
    run(site, None, "--until", "2026-06-30")
    assert dict(site.requests[-1].url.params) == {
        "oldest": "2026-04-01",
        "newest": "2026-06-30",
    }


def test_athlete_id_comes_from_the_environment(run):
    site = FakeIntervals([])
    run(site, None, env={"INTERVALS_ICU_ATHLETE_ID": "i12345"})
    assert site.requests[-1].url.path == "/api/v1/athlete/i12345/activities"


def test_confirmation_yes_uploads(run):
    garmin = FakeGarmin(tokens="none")
    run(FakeIntervals(RIDES), garmin, tty=True, confirm=True, env=WITH_LOGIN)
    assert garmin.uploaded == FILES


def test_confirmation_no_uploads_nothing(run):
    garmin = FakeGarmin()
    out, _ = run(FakeIntervals(RIDES), garmin, tty=True, confirm=False)
    assert "Cancelled, nothing changed" in out
    assert garmin.logins == []
    assert record() == {}


def test_without_a_terminal_nothing_is_uploaded_unasked(run):
    garmin = FakeGarmin()
    out, _ = run(FakeIntervals(RIDES), garmin)
    assert "pass --yes to run unattended" in out
    assert garmin.logins == []


@pytest.mark.parametrize(
    ("configured", "asked_for"),
    [
        ({}, ["  Email", "  Password"]),
        # What an untouched .env.example leaves behind: the names, with nothing in them.
        ({"GARMIN_EMAIL": "", "GARMIN_PASSWORD": ""}, ["  Email", "  Password"]),
        ({"GARMIN_EMAIL": "me@example.com"}, ["  Password"]),
        ({"GARMIN_PASSWORD": "hunter2"}, ["  Email"]),
        (WITH_LOGIN, []),
    ],
)
def test_only_the_missing_credentials_are_asked_for(
    run, monkeypatch, configured, asked_for
):
    answers = {"  Email": "me@example.com", "  Password": "hunter2"}
    asked = []

    def ask(prompt, **kw):
        asked.append((prompt, kw.get("password", False)))
        return answers.get(prompt, " 123456 ")

    monkeypatch.setattr(cli.Prompt, "ask", ask)
    for name, value in configured.items():
        monkeypatch.setenv(name, value)
    garmin = FakeGarmin(tokens="none")
    garmin.wants_mfa = True
    run(FakeIntervals(RIDES), garmin, "--yes", tty=True)

    assert garmin.logins == [("me@example.com", "hunter2")]
    # The one-time code comes last and is asked for whatever else is configured.
    assert [prompt for prompt, _ in asked][:-1] == asked_for
    assert garmin.mfa_codes == ["123456"]
    assert all(hidden for prompt, hidden in asked if prompt == "  Password")
    assert garmin.uploaded == FILES


def test_saved_token_means_no_question_at_all(run, monkeypatch):
    monkeypatch.setattr(
        cli.Prompt,
        "ask",
        lambda *a, **kw: pytest.fail("asked although a token is saved"),
    )
    site = FakeIntervals(RIDES[:2])
    run(site, None, "--yes", env=WITH_LOGIN)
    monkeypatch.delenv("GARMIN_EMAIL")
    monkeypatch.delenv("GARMIN_PASSWORD")
    site.activities = RIDES
    garmin = FakeGarmin(tokens="valid")
    run(site, garmin, "--yes", tty=True)
    assert garmin.uploaded == ["2026-10-03_i3.fit"]


def test_unattended_run_without_a_saved_login_explains_what_to_do(run):
    out, code = run(FakeIntervals(RIDES), FakeGarmin(tokens="none"), "--yes")
    assert code == 1
    assert "No saved Garmin login" in out
    assert record() == {}


def test_unattended_run_cannot_answer_a_one_time_code(run):
    garmin = FakeGarmin(tokens="none")
    garmin.wants_mfa = True
    out, code = run(FakeIntervals(RIDES), garmin, "--yes", env=WITH_LOGIN)
    assert code == 1
    assert "one-time code" in out
    assert garmin.uploaded == []


def test_failure_midway_keeps_what_was_uploaded_and_resumes(run):
    site = FakeIntervals(RIDES)
    out, code = run(
        site,
        FakeGarmin(tokens="none", uploads={FILES[1]: 429}),
        "--yes",
        env=WITH_LOGIN,
    )
    assert code == 1
    assert "Stopped after 1 of 2 rides" in out
    assert "rate limiting uploads" in out
    assert set(record()) == {"i1"}

    garmin = FakeGarmin(tokens="valid")
    run(site, garmin, "--yes")
    assert garmin.uploaded == [FILES[1]]


def test_interrupt_during_upload_exits_130(run):
    garmin = FakeGarmin(tokens="none")

    def interrupted(path):
        raise KeyboardInterrupt

    garmin.upload_activity = interrupted
    out, code = run(FakeIntervals(RIDES), garmin, "--yes", env=WITH_LOGIN)
    assert code == 130
    assert "Stopped after 0 of 2 rides" in out
    assert "Interrupted" in out


def test_unreadable_ride_is_skipped_and_the_others_still_go(run):
    site = FakeIntervals(RIDES)
    serve = site.handler

    def junk_for_the_first_ride(request):
        if request.url.path.endswith("/i1/file"):
            return httpx.Response(200, content=b"junk")
        return serve(request)

    site.handler = junk_for_the_first_ride
    garmin = FakeGarmin(tokens="none")
    out, code = run(site, garmin, "--yes", env=WITH_LOGIN)
    assert code == 0
    assert "Skipped" in out
    assert "not a readable FIT file" in out
    assert garmin.uploaded == [FILES[1]]


def test_nothing_usable_ends_before_any_question(run):
    site = FakeIntervals(RIDES, fit=b"junk")
    garmin = FakeGarmin()
    out, code = run(site, garmin, "--yes")
    assert code == 0
    assert out.count("Skipped") == 2
    assert garmin.logins == []


# --- The copy Garmin Connect sends back to intervals.icu ---------------------------


def test_copy_garmin_sends_back_is_deleted_right_after_the_upload(run):
    site = FakeIntervals(RIDES)
    out, code = run(
        site, FakeGarmin(tokens="none", sends_back_to=site), "--yes", env=WITH_LOGIN
    )
    assert code == 0
    assert site.deleted == ["g-i1", "g-i3"]
    # The Karoo originals and the run from the Garmin watch are all still there.
    assert [a["id"] for a in site.activities] == ["i1", "i2", "i3"]
    assert out.count("Garmin's copy removed from intervals.icu") == 2
    assert "not back from Garmin Connect yet" not in out


def test_run_waits_for_a_copy_that_takes_a_moment(run, monkeypatch):
    site = FakeIntervals(RIDES, late=True)
    naps = []

    def sleep(seconds):
        naps.append(seconds)
        site.deliver()

    monkeypatch.setattr(cli, "COPY_WAIT", 60)
    monkeypatch.setattr(cli.time, "sleep", sleep)
    run(site, FakeGarmin(tokens="none", sends_back_to=site), "--yes", env=WITH_LOGIN)
    assert naps == [cli.COPY_POLL]
    assert site.deleted == ["g-i1", "g-i3"]


def test_run_gives_up_waiting_and_leaves_a_late_copy_to_the_next_run(run):
    site = FakeIntervals(RIDES, late=True)
    out, code = run(
        site, FakeGarmin(tokens="none", sends_back_to=site), "--yes", env=WITH_LOGIN
    )
    assert code == 0
    assert site.deleted == []
    assert "2 copies not back from Garmin Connect yet; the next run removes them" in out

    # Hours later Garmin delivers; nothing is left to upload, only to tidy up.
    site.deliver()
    garmin = FakeGarmin()
    out, _ = run(site, garmin, "--yes")
    assert "2 copies from Garmin Connect to delete from intervals.icu" in out
    assert site.deleted == ["g-i1", "g-i3"]
    assert garmin.logins == []


@pytest.mark.parametrize(
    "settings",
    [
        {"icu_garmin_sync_activities": False},
        {
            "icu_garmin_sync_activities": True,
            "garmin_sync_activity_types": ["Run", "Swim"],
        },
    ],
)
def test_no_waiting_when_the_account_takes_no_rides_from_garmin(
    run, monkeypatch, settings
):
    monkeypatch.setattr(cli, "COPY_WAIT", 60)
    monkeypatch.setattr(
        cli.time, "sleep", lambda s: pytest.fail("waited for a copy that cannot come")
    )
    site = FakeIntervals(RIDES)
    site.athlete = settings
    garmin = FakeGarmin(tokens="none")
    out, code = run(site, garmin, "--yes", env=WITH_LOGIN)
    assert code == 0
    assert garmin.uploaded == FILES
    assert "sends each ride back" not in out
    assert "not back from Garmin Connect yet" not in out
    # One look at the activity list and no second one to watch for copies.
    assert sum(r.url.path.endswith("/activities") for r in site.requests) == 1


def test_a_copy_that_is_there_anyway_is_still_removed(run):
    # The settings say no rides come from Garmin, yet one sits in the list, e.g.
    # from before the setting changed.
    site = FakeIntervals([*RIDES, garmin_copy(RIDES[0])])
    site.athlete = {"icu_garmin_sync_activities": False}
    run(site, FakeGarmin(tokens="none"), "--yes", env=WITH_LOGIN)
    assert site.deleted == ["g-i1"]


def test_settings_are_not_asked_for_when_nothing_is_uploaded(run):
    site = FakeIntervals([*RIDES, garmin_copy(RIDES[0])])
    run(site, None, "--cleanup", "--yes")
    assert not any(r.url.path.endswith("/athlete/0") for r in site.requests)


def test_cleanup_deletes_copies_and_uploads_nothing(run):
    site = FakeIntervals([*RIDES, garmin_copy(RIDES[0])])
    garmin = FakeGarmin()
    out, code = run(site, garmin, "--cleanup", "--yes")
    assert code == 0
    assert site.deleted == ["g-i1"]
    # Both Karoo rides are still waiting for their upload, and stay that way.
    assert garmin.logins == []
    assert garmin.uploaded == []
    assert site.downloads == []
    assert record() == {}
    assert "to upload" not in out


def test_cleanup_finds_a_copy_of_a_ride_this_tool_never_recorded(run):
    # E.g. after uploaded.json was lost, or the ride was imported on Garmin by hand.
    site = FakeIntervals([RIDES[2], garmin_copy(RIDES[2])])
    run(site, None, "--cleanup", "--yes")
    assert site.deleted == ["g-i3"]


def test_cleanup_with_nothing_to_clean(run):
    out, code = run(FakeIntervals(RIDES), None, "--cleanup", "--yes")
    assert code == 0
    assert "No copies from Garmin Connect in this period, nothing to do" in out


def test_copies_are_only_deleted_after_a_yes(run):
    site = FakeIntervals([*RIDES, garmin_copy(RIDES[0])])
    out, _ = run(site, None, "--cleanup", tty=True, confirm=False)
    assert "Cancelled, nothing changed" in out
    assert site.deleted == []

    # And without a terminal there is nobody to say yes.
    out, _ = run(site, None, "--cleanup")
    assert "pass --yes to run unattended" in out
    assert site.deleted == []


def test_dry_run_lists_copies_and_deletes_nothing(run):
    site = FakeIntervals([*RIDES, garmin_copy(RIDES[0])])
    out, _ = run(site, None, "--dry-run")
    assert "1 copy from Garmin Connect to delete from intervals.icu" in out
    assert "Springfield Cycling" in out
    assert site.deleted == []


@pytest.mark.parametrize(
    ("argv", "copies", "question"),
    [
        ((), 0, "Upload 2 rides to Garmin Connect?"),
        (
            (),
            1,
            "Upload 2 rides to Garmin Connect and delete 1 copy from intervals.icu?",
        ),
        (("--cleanup",), 1, "Delete 1 copy from intervals.icu?"),
    ],
)
def test_the_question_names_everything_a_yes_sets_in_motion(
    run, monkeypatch, argv, copies, question
):
    asked = []
    monkeypatch.setattr(
        cli.Confirm, "ask", lambda prompt, **kw: asked.append(prompt.strip()) or False
    )
    # A copy of a ride from before the period's uploads, e.g. one put on Garmin by hand.
    extra = [garmin_copy(RIDES[0])][:copies]
    run(FakeIntervals([*RIDES, *extra]), None, *argv, tty=True)
    assert asked == [question]


def test_a_ride_garmin_already_had_is_not_waited_for(run, monkeypatch):
    monkeypatch.setattr(cli, "COPY_WAIT", 60)
    monkeypatch.setattr(
        cli.time, "sleep", lambda s: pytest.fail("waited for a copy that will not come")
    )
    site = FakeIntervals([RIDES[2]])
    out, code = run(
        site,
        FakeGarmin(tokens="none", uploads={FILES[1]: 409}),
        "--yes",
        env=WITH_LOGIN,
    )
    assert code == 0
    assert "was already there" in out
    assert "not back from Garmin Connect yet" not in out


def test_copies_of_rides_that_got_through_wait_for_the_next_run_after_a_failure(run):
    site = FakeIntervals(RIDES)
    garmin = FakeGarmin(tokens="none", uploads={FILES[1]: 429}, sends_back_to=site)
    _, code = run(site, garmin, "--yes", env=WITH_LOGIN)
    assert code == 1
    assert site.deleted == []

    run(site, FakeGarmin(tokens="valid", sends_back_to=site), "--yes")
    assert site.deleted == ["g-i1", "g-i3"]


# --- What the Karoo leaves out, and replacing rides that went up without it ---------


def session_of(filename: str) -> dict:
    return fit._decode(Path("fit/garmin") / filename)["session_mesgs"][0]


def test_uploaded_file_carries_calories_work_and_the_kind_of_cycling(run):
    rides = [
        activity(
            "i1", "2026-10-01T15:40:00", calories=572, icu_joules=526368, trainer=True
        ),
        activity(
            "i3",
            "2026-10-03T09:30:00",
            calories=1760,
            icu_joules=1619930,
            type="GravelRide",
        ),
    ]
    garmin = FakeGarmin(tokens="none")
    out, _ = run(FakeIntervals(rides), garmin, "--yes", env=WITH_LOGIN)
    indoor, gravel = session_of(FILES[0]), session_of(FILES[1])
    assert (indoor["total_calories"], indoor["total_work"], indoor["sub_sport"]) == (
        572,
        526368,
        "indoor_cycling",
    )
    assert (gravel["total_calories"], gravel["total_work"], gravel["sub_sport"]) == (
        1760,
        1619930,
        "gravel_cycling",
    )
    # And that is what Garmin reads from them.
    assert [(a["calories"], a["subSport"]) for a in garmin.on_garmin] == [
        (572, "indoor_cycling"),
        (1760, "gravel_cycling"),
    ]
    assert "Indoor cycling" in out
    assert "Gravel cycling" in out
    assert "1760" in out


def test_a_ride_intervals_knows_no_calories_for_goes_up_without(run):
    rides = [activity("i1", "2026-10-01T15:40:00", calories=None, icu_joules=None)]
    _, code = run(
        FakeIntervals(rides), FakeGarmin(tokens="none"), "--yes", env=WITH_LOGIN
    )
    assert code == 0
    assert "total_calories" not in session_of(FILES[0])


def test_the_copy_is_rewritten_on_every_run_with_what_intervals_says_now(run):
    site = FakeIntervals([activity("i1", "2026-10-01T15:40:00", calories=500)])
    run(site, None, "--dry-run")
    assert session_of(FILES[0])["total_calories"] == 500
    site.activities[0]["calories"] = 520
    site.activities[0]["type"] = "MountainBikeRide"
    run(site, None, "--dry-run")
    assert (
        session_of(FILES[0])["total_calories"],
        session_of(FILES[0])["sub_sport"],
    ) == (520, "mountain")
    # The original was fetched once.
    assert len(site.downloads) == 1


def uploaded_once(run, site) -> FakeGarmin:
    """A Garmin account that got the site's rides before intervals.icu had calories."""
    for a in site.activities:
        a["calories"] = None
    garmin = FakeGarmin(tokens="none", sends_back_to=site)
    run(site, garmin, "--yes", env=WITH_LOGIN)
    assert garmin.on_garmin
    assert all(a["calories"] is None for a in garmin.on_garmin)
    for a in site.activities:
        a["calories"] = 650
    return garmin


def test_replace_deletes_the_old_version_and_uploads_the_new_one(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    old_ids = [a["activityId"] for a in garmin.on_garmin]

    out, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 0
    assert garmin.deleted == old_ids
    assert [a["calories"] for a in garmin.on_garmin] == [650, 650]
    assert not set(old_ids) & {a["activityId"] for a in garmin.on_garmin}
    assert out.count("replaced") == 2
    assert "2 to upload (2 of them again)" in out
    assert set(record()) == {"i1", "i3"}
    # The new uploads came back to intervals.icu like any other, and were removed there.
    assert site.deleted == ["g-i1", "g-i3", "g-i1", "g-i3"]
    assert [a["id"] for a in site.activities] == ["i1", "i2", "i3"]


def test_replace_only_touches_the_period_asked_for(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    kept = garmin.on_garmin[0]["activityId"]
    run(
        site,
        garmin,
        "--replace",
        "--yes",
        "--since",
        "2026-10-03",
        "--until",
        "2026-10-03",
        env=WITH_LOGIN,
    )
    assert garmin.uploaded[2:] == [FILES[1]]
    assert kept in {a["activityId"] for a in garmin.on_garmin}
    assert [a["calories"] for a in garmin.on_garmin] == [None, 650]


def test_replace_also_uploads_what_was_never_uploaded(run):
    site = FakeIntervals(RIDES[:2])
    garmin = uploaded_once(run, site)
    site.activities.append(dict(RIDES[2]))
    out, _ = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert "2 to upload (1 of them again)" in out
    assert len(garmin.on_garmin) == 2
    assert len(garmin.deleted) == 1


def test_replace_asks_with_the_deletion_spelled_out(run, monkeypatch):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    asked = []
    monkeypatch.setattr(
        cli.Confirm, "ask", lambda prompt, **kw: asked.append(prompt.strip()) or False
    )
    run(site, garmin, "--replace", tty=True)
    assert asked == [
        "Upload 2 rides to Garmin Connect, deleting 2 old versions there first?"
    ]
    assert garmin.deleted == []


def test_replace_dry_run_touches_nothing(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    logins = len(garmin.logins)
    out, _ = run(site, garmin, "--replace", "--dry-run")
    assert "2 to upload (2 of them again)" in out
    assert garmin.deleted == []
    assert len(garmin.logins) == logins
    assert set(record()) == {"i1", "i3"}


def test_replace_uploads_a_ride_whose_old_version_was_deleted_by_hand(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    garmin.on_garmin = []
    out, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 0
    assert garmin.deleted == []
    assert len(garmin.on_garmin) == 2
    assert "replaced" not in out


def test_replace_says_so_when_garmin_keeps_the_version_it_has(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    # Garmin has the rides, but files them under another device, so the old
    # versions are not found.
    for a in garmin.on_garmin:
        a["deviceId"] = 3999999999
    garmin.upload_status = {FILES[0]: 409, FILES[1]: 409}
    out, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 0
    assert garmin.deleted == []
    assert out.count("not replaced: Garmin Connect kept the version it has") == 2
    assert "not back from Garmin Connect yet" not in out


def test_failed_delete_stops_the_run_and_the_ride_stays_recorded(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    garmin.fail_delete = True
    out, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 1
    assert "Stopped after 0 of 2 rides" in out
    assert "did not delete activity" in out
    assert len(garmin.on_garmin) == 2
    assert set(record()) == {"i1", "i3"}


def test_upload_that_fails_after_the_delete_is_made_up_for_by_the_next_run(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    garmin.upload_status = {FILES[0]: 500}
    _, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 1
    # Deleted on Garmin and not uploaded again: the record must not claim otherwise.
    assert set(record()) == {"i3"}
    assert len(garmin.on_garmin) == 1

    garmin.upload_status = {}
    out, _ = run(site, garmin, "--yes", env=WITH_LOGIN)
    assert "1 to upload · 1 already uploaded" in out
    assert len(garmin.on_garmin) == 2
    assert set(record()) == {"i1", "i3"}


def test_replace_refuses_to_pick_between_two_activities_at_the_same_start(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    # The real Edge recorded the same ride alongside the Karoo.
    garmin.on_garmin.append(
        {
            **garmin.on_garmin[0],
            "activityId": 9999,
            "startTimeGMT": "2026-10-01 15:40:02",
        }
    )
    out, code = run(site, garmin, "--replace", "--yes", env=WITH_LOGIN)
    assert code == 1
    assert "2 activities from this device" in out
    assert garmin.deleted == []


def test_cleanup_wins_over_replace(run):
    site = FakeIntervals(RIDES)
    garmin = uploaded_once(run, site)
    uploads = len(garmin.uploaded)
    run(site, garmin, "--cleanup", "--replace", "--yes")
    assert len(garmin.uploaded) == uploads
    assert garmin.deleted == []


def test_missing_unit_id_is_explained(run):
    out, code = run(FakeIntervals(RIDES), None, "--dry-run", unit_id=None)
    assert code == 1
    assert "Set GARMIN_UNIT_ID" in out


def test_unit_id_must_be_a_number(run):
    out, code = run(FakeIntervals(RIDES), None, "--dry-run", unit_id="3G1234")
    assert code == 1
    assert "GARMIN_UNIT_ID, GARMIN_PRODUCT_ID" in out


def test_missing_api_key_is_explained(run):
    out, code = run(FakeIntervals(RIDES), None, "--dry-run", key=None)
    assert code == 1
    assert "No intervals.icu API key" in out


@pytest.mark.parametrize("configured", [None, ""])
def test_missing_api_key_is_asked_for_in_a_terminal(run, monkeypatch, configured):
    asked = []

    def ask(prompt, **kw):
        asked.append((prompt, kw.get("password", False)))
        return " typedkey "

    monkeypatch.setattr(cli.Prompt, "ask", ask)
    if configured is not None:
        monkeypatch.setenv("INTERVALS_ICU_API_KEY", configured)
    site = FakeIntervals([])
    out, code = run(site, None, "--dry-run", tty=True, key=None)
    assert code == 0
    # Hidden while typing, like a password.
    assert asked == [("  API key", True)]
    assert "https://intervals.icu/settings" in out
    assert (
        site.requests[-1].headers["authorization"]
        == httpx.BasicAuth("API_KEY", "typedkey")._auth_header
    )


def test_empty_answer_for_the_api_key_is_an_error(run, monkeypatch):
    monkeypatch.setattr(cli.Prompt, "ask", lambda *a, **kw: "  ")
    site = FakeIntervals(RIDES)
    out, code = run(site, None, "--dry-run", tty=True, key=None)
    assert code == 1
    assert "No intervals.icu API key" in out
    assert site.requests == []


def test_api_key_flag_wins_over_the_environment(run):
    site = FakeIntervals([])
    run(site, None, "--api-key", "fromflag", key="fromenv")
    assert (
        site.requests[-1].headers["authorization"]
        == httpx.BasicAuth("API_KEY", "fromflag")._auth_header
    )


def test_rejected_api_key_points_to_the_settings_page(run):
    out, code = run(FakeIntervals([], status=403), None, "--dry-run")
    assert code == 1
    assert "rejected the credentials" in out
    assert "intervals.icu/settings" in out


def test_state_dir_follows_xdg(tmp_path):
    assert cli.state_dir() == tmp_path / "state" / "karoo-to-garmin"


@pytest.mark.parametrize(
    ("seconds", "text"), [(840, "14 min"), (7200, "2:00 h"), (3600, "1:00 h")]
)
def test_fmt_duration(seconds, text):
    assert cli.fmt_duration(seconds) == text
