"""
Upload Hammerhead Karoo rides from intervals.icu to Garmin Connect.

Garmin Connect ignores rides from other brands for Training Status, load and
badges. So each Karoo ride is fetched from intervals.icu, rewritten to name your
own Garmin device as its recorder, and uploaded. Rides that a Garmin device
recorded are never touched: they are on Garmin Connect already.

Garmin Connect passes every new ride on to intervals.icu, where it would show
up a second time. That copy is deleted again right after the upload.

Nothing is uploaded or deleted without confirmation, and a ride is only
uploaded once.
"""

import argparse
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import NoReturn

from dotenv import find_dotenv, load_dotenv
from rich.console import Console, JustifyMethod
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from . import __version__
from .errors import (
    FitError,
    GarminAuthError,
    GarminError,
    IntervalsAuthError,
    KarooToGarminError,
)
from .fit import Additions, Device, convert
from .garmin import DUPLICATE, GarminConnect, Uploaded, find_upload
from .intervals import Activity, Client, garmin_copies, karoo_rides
from .store import Store

PROG = "karoo-to-garmin"
EDGE_1050 = 4440
DEFAULT_DAYS = 90

# Garmin's copy of the first test ride was in intervals.icu four seconds after
# the upload. A minute leaves room for a slow day without holding up a run for long.
COPY_WAIT = 60
COPY_POLL = 5

console = Console(highlight=False)

# The preview's columns, and the side each one is aligned to.
COLUMNS: tuple[tuple[str, JustifyMethod], ...] = (
    ("#", "right"),
    ("Date", "left"),
    ("Start", "left"),
    ("Ride", "left"),
    ("Sport", "left"),
    ("Distance", "right"),
    ("Moving", "right"),
    ("kcal", "right"),
)

PANEL_WIDTH = 78


def panel(body: str, title: str, border_style: str) -> Panel:
    """
    A bordered box of readable width.

    Rich panels fill the terminal by default, which stretches two lines of
    text across a wide window. The width is capped at ``PANEL_WIDTH``; a
    narrower terminal still wins.
    """
    return Panel(
        body,
        title=title,
        border_style=border_style,
        width=min(PANEL_WIDTH, console.width),
    )


def fail(message: str) -> NoReturn:
    """
    Print an error panel and end the program with exit code 1.

    This never returns. The functions that resolve the configuration rely on
    that: they call it where a value is missing and carry on as if it were
    there.
    """
    console.print(panel(message, "Error", "red"))
    raise SystemExit(1)


def explain(exc: KarooToGarminError) -> str:
    """
    The library's message, plus what to do about it on the command line.

    The exceptions say what happened; where to click to fix it is knowledge
    about this command line, so it is added here. Other messages are escaped,
    because they can quote a file name or a server's answer, and Rich would
    read square brackets in those as markup.
    """
    if isinstance(exc, IntervalsAuthError):
        return (
            f"{exc}\n"
            "Check the API key at https://intervals.icu/settings (bottom of the page)."
        )
    return escape(str(exc))


# --- Configuration ------------------------------------------------------------


def state_dir() -> Path:
    """
    The directory for what has to outlast a run, which is the Garmin login token.

    It follows the XDG convention: ``$XDG_STATE_HOME``, or ``~/.local/state``.
    The token is kept there and not in the working directory so it can never
    end up in a commit, and so the same login serves wherever the tool is
    started from.
    """
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / PROG


def build_parser() -> argparse.ArgumentParser:
    """
    The command line's flags.

    The module docstring doubles as the text of ``--help``, which is why it is
    written for the person using the tool. Dates are parsed by argparse
    itself, so a mistyped date is rejected with a usage message before
    anything is fetched.
    """
    p = argparse.ArgumentParser(
        prog=PROG,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        metavar="DATE",
        help="Oldest ride to look at, as YYYY-MM-DD "
        f"(default: {DEFAULT_DAYS} days ago)",
    )
    p.add_argument(
        "--until",
        type=date.fromisoformat,
        metavar="DATE",
        help="Newest ride to look at (default: today)",
    )
    p.add_argument(
        "--dir",
        type=Path,
        default=Path("fit"),
        help="Where the FIT files are kept (default: ./fit)",
    )
    p.add_argument(
        "--api-key", help="intervals.icu API key (env: INTERVALS_ICU_API_KEY)"
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and rewrite the rides, never upload or delete",
    )
    p.add_argument(
        "--replace",
        action="store_true",
        help="Upload the rides of the period again, also those already on "
        "Garmin Connect; "
        "the version there is deleted first",
    )
    p.add_argument(
        "--cleanup",
        action="store_true",
        help="Upload nothing; only delete the copies Garmin Connect sent back "
        "to intervals.icu",
    )
    p.add_argument("--yes", action="store_true", help="Upload without asking")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def resolve_api_key(args: argparse.Namespace) -> str:
    """
    The intervals.icu API key from the flag, the environment, or the keyboard.

    The three are tried in that order, so a key that is configured is used
    without a question. Only when there is none, and a person is at the
    terminal, it is asked for, with a line on where to find it. The input is
    hidden like a password, and a typed key is used for this run only and
    never written anywhere.

    Without a terminal, or with an empty answer, this ends the program with an
    error panel.
    """
    key = args.api_key or os.environ.get("INTERVALS_ICU_API_KEY")
    if key:
        return key
    if sys.stdin.isatty():
        console.print(
            "\n  [dim]intervals.icu API key: it lets this tool read your rides.\n"
            "  You find it at the bottom of https://intervals.icu/settings[/]"
        )
        key = Prompt.ask("  API key", password=True).strip()
    if not key:
        fail(
            "No intervals.icu API key.\n\n"
            "Pass --api-key, set INTERVALS_ICU_API_KEY, or put it in a .env file.\n"
            "You find the key at the bottom of https://intervals.icu/settings"
        )
    return key


def resolve_device() -> Device:
    """
    The Garmin device the rides are attributed to, from the environment.

    Unlike the credentials this is never asked for at the keyboard. It is not
    a secret, and it has to be identical on every run: Garmin ties product id
    and unit id together, and a typo would produce files that upload fine but
    count for nothing.

    A missing unit id, or a value that is not a whole number, ends the program
    with an error panel that says where the unit id is found.
    """
    unit_id = os.environ.get("GARMIN_UNIT_ID")
    if not unit_id:
        fail(
            "No Garmin device to attribute the rides to.\n\n"
            "Set GARMIN_UNIT_ID to the Unit ID of a Garmin device you own, "
            "e.g. in the .env file.\n"
            "Garmin Connect app: Devices → your device → System → About.\n"
            "GARMIN_PRODUCT_ID defaults to 4440, the Edge 1050."
        )
    software = os.environ.get("GARMIN_SOFTWARE_VERSION")
    try:
        return Device(
            product=int(os.environ.get("GARMIN_PRODUCT_ID") or EDGE_1050),
            unit_id=int(unit_id),
            software_version=int(software) if software else None,
        )
    except ValueError:
        fail(
            "GARMIN_UNIT_ID, GARMIN_PRODUCT_ID and GARMIN_SOFTWARE_VERSION "
            "must be whole numbers."
        )


# --- Garmin login -------------------------------------------------------------


def ask_credentials() -> tuple[str, str]:
    """
    The Garmin email and password, from the environment or the keyboard.

    ``GarminConnect.login()`` only calls this when no saved token works, so on
    most runs nobody is asked. Each of the two is taken from the environment
    when it is set and asked for otherwise, the password with hidden input.
    Neither is written anywhere.

    Without a terminal there is nobody to ask. That raises ``GarminAuthError``
    with the two ways out: configure both values, or log in once by hand.
    """
    email, password = os.environ.get("GARMIN_EMAIL"), os.environ.get("GARMIN_PASSWORD")
    if email and password:
        return email, password
    if not sys.stdin.isatty():
        msg = (
            "No saved Garmin login. Set GARMIN_EMAIL and GARMIN_PASSWORD, "
            "or run once in a terminal to log in."
        )
        raise GarminAuthError(msg)
    console.print(
        "\n  [dim]Garmin Connect login: the email and password you use at "
        "https://connect.garmin.com\n"
        "  Neither is stored; only a login token is kept for the next run.[/]"
    )
    return email or Prompt.ask("  Email"), password or Prompt.ask(
        "  Password", password=True
    )


def ask_mfa_code() -> str:
    """
    The one-time code Garmin emails during a login.

    python-garminconnect calls this in the middle of a password login, at the
    moment Garmin has sent the code. A code is only valid briefly and only for
    that login, so there is nothing that could be configured ahead of time: it
    is always asked for and never stored.

    Without a terminal this raises ``GarminAuthError``, which abandons the
    login.
    """
    if not sys.stdin.isatty():
        msg = (
            "Garmin Connect asks for a one-time code; "
            "run once in a terminal to enter it."
        )
        raise GarminAuthError(msg)
    console.print(
        "\n  [dim]Garmin has just sent a one-time code to your email address.[/]"
    )
    return Prompt.ask("  One-time code").strip()


# --- Output -------------------------------------------------------------------


def fmt_duration(seconds: int) -> str:
    """
    A duration for the preview: "14 min", or "2:27 h" from one hour on.

    Seconds are rounded to whole minutes. The preview is for recognising a
    ride, and more precision would only add noise.
    """
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}:{minutes:02d} h" if hours else f"{minutes} min"


def render_table(rides: list[Activity]) -> Table:
    """
    The preview: one row for each ride that is about to be uploaded.

    Ride names are free text from intervals.icu. They are escaped, since Rich
    would read square brackets in a name as markup.
    """
    table = Table(box=None, pad_edge=False, header_style="bold")
    for column, justify in COLUMNS:
        table.add_column(column, justify=justify)
    for n, ride in enumerate(rides, 1):
        table.add_row(
            str(n),
            f"{ride.start:%a %Y-%m-%d}",
            f"{ride.start:%H:%M}",
            escape(ride.name),
            sport_label(ride),
            f"{ride.distance / 1000:.1f} km",
            fmt_duration(ride.moving_time),
            str(ride.calories or "—"),
        )
    return table


def sport_label(ride: Activity) -> str:
    """
    The kind of cycling the ride will be filed under on Garmin Connect, in words.

    A ride without a sub sport stays what the Karoo recorded, plain cycling.
    """
    return (ride.sub_sport or "cycling").replace("_", " ").capitalize()


def count(n: int, singular: str, plural: str | None = None) -> str:
    """
    A number with its noun in the right form: "1 ride", "3 rides", "2 copies".

    The plural is the singular with an "s" unless another is given, which is
    all the nouns of this tool need.
    """
    return f"{n} {singular if n == 1 else plural or singular + 's'}"


def describe(device: Device) -> str:
    """
    One line naming the device the rides will be attributed to.

    It is printed above the preview so a wrong model or unit id is noticed
    before anything is uploaded. The firmware is turned from FIT notation
    (3133) into what the device itself shows (31.33).
    """
    firmware = (
        f" · firmware {device.software_version / 100:.2f}"
        if device.software_version
        else ""
    )
    return f"Recorded as: Garmin {device.name} · unit {device.unit_id}{firmware}"


# --- Main ---------------------------------------------------------------------


def prepare(
    client: Client, store: Store, rides: list[Activity], device: Device
) -> tuple[list[Activity], list[str]]:
    """
    Fetch what is not on disk yet, rewrite every ride, and say which rides are ready.

    An original is downloaded once and then reused. The copy for Garmin is
    made anew each time, because what goes into it can change between runs:
    the device in the configuration, and the calories and activity type
    intervals.icu has for the ride. A ride whose file cannot be read or
    rewritten is left out of the result and described in the second list; the
    other rides are not affected.

    A failure to reach intervals.icu is not collected that way. It is raised
    and ends the run, since it would hit every ride after it as well.
    """
    ready, problems = [], []
    with console.status("  Fetching and rewriting FIT files …"):
        for ride in rides:
            original, converted = store.original(ride), store.converted(ride)
            try:
                if not original.exists():
                    original.parent.mkdir(parents=True, exist_ok=True)
                    original.write_bytes(client.original_file(ride.id))
                converted.parent.mkdir(parents=True, exist_ok=True)
                convert(
                    original,
                    converted,
                    device,
                    Additions(ride.calories, ride.work, ride.sub_sport),
                )
            except FitError as exc:
                problems.append(f"{ride.start:%Y-%m-%d} {ride.name}: {exc}")
            else:
                ready.append(ride)
    return ready, problems


def await_copies(
    client: Client, since: date, until: date, expected: list[Activity]
) -> list[Activity]:
    """
    Wait for Garmin's copies of the rides just uploaded, and return all copies.

    Garmin sends a new activity on within seconds, but not instantly, so the
    activity list is read again every ``COPY_POLL`` seconds until a copy of
    each ride in ``expected`` is there. After ``COPY_WAIT`` seconds the wait is
    given up and whatever has arrived is returned. A copy that comes later,
    which with Garmin can mean hours, is not lost: the next run, or a run with
    ``--cleanup``, finds it in the same list and removes it then.

    The result holds every copy in the period, so one left over from an
    earlier run is included.
    """
    deadline = time.monotonic() + COPY_WAIT
    while True:
        copies = garmin_copies(client.activities(since, until))
        arrived = {copy.start for copy in copies}
        if (
            all(ride.start in arrived for ride in expected)
            or time.monotonic() >= deadline
        ):
            return copies
        time.sleep(COPY_POLL)


def main() -> None:
    """
    Entry point of the ``karoo-to-garmin`` command.

    This runs ``run()`` and turns the two expected ways of stopping early into
    clean exits. Ctrl-C, or Ctrl-D at a prompt, exits with 130 and a reminder
    that rides already uploaded stay uploaded. A ``KarooToGarminError`` is
    shown as an error panel and exits with 1. Anything else is a bug and keeps
    its traceback.
    """
    try:
        run()
    except KeyboardInterrupt, EOFError:
        console.print(
            "\n  Interrupted. Rides already uploaded stay uploaded; "
            "run again for the rest.\n"
        )
        raise SystemExit(130) from None
    except KarooToGarminError as exc:
        fail(explain(exc))


def today() -> date:
    """
    The rider's own calendar day, which is what "until today" means to them.

    It is taken in the local zone on purpose. A ride finished late in the
    evening belongs to today for the rider, whatever the date is in UTC.
    """
    return datetime.now().astimezone().date()


def run() -> None:
    """
    The whole flow, from reading the configuration to the last deleted copy.

    The order is chosen so that nothing reaches Garmin by accident. The
    configuration is resolved first, so a missing unit id fails before any
    request. Then the Karoo rides are listed, those already recorded as
    uploaded are dropped, and the rest are fetched, rewritten and shown,
    together with any copies Garmin sent back after an earlier run.

    With ``--replace`` the rides already uploaded are not dropped but sent
    again, each after its old version on Garmin Connect has been deleted. With
    ``--cleanup`` the uploading part is left out entirely and only the copies
    are dealt with.

    Only after that preview can the run change anything, and it stops instead
    on ``--dry-run``, without a terminal unless ``--yes`` was given, and when
    the question is answered with no. The Garmin login comes after the
    question, so looking at the preview never costs a login.

    Deleting comes last: the run waits for Garmin's copies of the new rides to
    arrive in intervals.icu and removes them, so the training load there is
    not counted twice. An account that takes no rides from Garmin gets no
    copies, and for it the wait is skipped.
    """
    args = build_parser().parse_args()
    # From the working directory, not from wherever the package is installed.
    load_dotenv(find_dotenv(usecwd=True))
    device = resolve_device()
    client = Client(
        resolve_api_key(args), os.environ.get("INTERVALS_ICU_ATHLETE_ID") or "0"
    )
    store = Store(args.dir)
    until = args.until or today()
    since = args.since or until - timedelta(days=DEFAULT_DAYS)

    activities = client.activities(since, until)
    rides = karoo_rides(activities)
    copies = garmin_copies(activities)
    pending = selected(args, store, rides)
    done = sum(store.is_uploaded(r) for r in rides)

    console.print()
    period = f"Karoo rides {since} to {until}"
    console.print(panel(period, "intervals.icu → Garmin Connect", "cyan"))
    console.print(f"  [dim]{describe(device)}[/]\n")
    if not pending and not copies:
        console.print(f"  {nothing_found(args, rides, done)}, nothing to do.\n")
        return

    ready, problems = prepare(client, store, pending, device) if pending else ([], [])
    replacing = [r for r in ready if store.is_uploaded(r)]
    if pending:
        console.print(render_table(ready))
        again = f" ({len(replacing)} of them again)" if replacing else ""
        folder = escape(str(args.dir / "garmin"))
        console.print(
            f"  {len(ready)} to upload{again} · {done} already uploaded · "
            f"files in {folder}\n"
        )
    show_problems_and_copies(problems, copies)

    if not ready and not copies:
        return
    if args.dry_run:
        console.print("  [dim]--dry-run, nothing uploaded and nothing deleted.[/]\n")
        return
    # Asked once, and only when something is about to be uploaded: without the
    # sync from Garmin no copy comes back, and the run must not wait for one.
    comes_back = bool(ready) and client.garmin_delivers_rides()
    if comes_back:
        console.print(
            "  [dim]Garmin Connect sends each ride back to intervals.icu. "
            "Those copies are deleted there again.[/]"
        )
    if not confirmed(args, question(ready, copies, replacing)):
        return

    new = upload(store, device, ready, replacing, (since, until)) if ready else []
    if new and comes_back:
        with console.status(
            "  Waiting for Garmin Connect to send the rides back to intervals.icu …"
        ):
            copies = await_copies(client, since, until, new)
    remove_copies(client, copies, new if comes_back else [])


def selected(
    args: argparse.Namespace, store: Store, rides: list[Activity]
) -> list[Activity]:
    """
    The rides this run is to upload, depending on the mode it is in.

    A plain run takes the rides that are not recorded as uploaded.
    ``--replace`` takes every ride of the period, uploaded or not, and
    ``--cleanup`` takes none.
    """
    if args.cleanup:
        return []  # the run goes straight to the copies
    if args.replace:
        return rides
    return [r for r in rides if not store.is_uploaded(r)]


def nothing_found(args: argparse.Namespace, rides: list[Activity], done: int) -> str:
    """
    Why there is nothing to do, in the words that fit the mode the run is in.

    ``done`` is the number of rides the record has for the period, so the
    message also confirms that the earlier uploads are known.
    """
    if args.cleanup:
        return "No copies from Garmin Connect in this period"
    if rides:
        return f"All {done} Karoo rides are on Garmin Connect"
    return "No Karoo rides in this period"


def show_problems_and_copies(problems: list[str], copies: list[Activity]) -> None:
    """
    The rest of the preview: skipped rides, and copies about to be deleted.

    Both are printed before the question is asked, so the user sees what a
    yes will do and what will be left out.
    """
    for problem in problems:
        console.print(f"  [yellow]Skipped[/] {escape(problem)}")
    if problems:
        console.print()
    if copies:
        # An English sentence that happens to contain "delete from", not a query.
        n = count(len(copies), "copy", "copies")
        title = f"{n} from Garmin Connect to delete from intervals.icu"  # noqa: S608
        console.print(f"  [bold]{title}[/]")
        console.print(render_table(copies))
        console.print()


def confirmed(args: argparse.Namespace, ask: str) -> bool:
    """
    Whether the run may go on to change things.

    ``--yes`` answers for the user. Without it somebody has to be at the
    terminal: a run that cannot ask does nothing, since neither an upload nor
    a deletion should ever happen because nobody was there to say no.
    """
    if args.yes:
        return True
    if not sys.stdin.isatty():
        console.print("  [yellow]Not a terminal; pass --yes to run unattended.[/]\n")
        return False
    if not Confirm.ask(f"  {ask}", default=False):
        console.print("\n  Cancelled, nothing changed.\n")
        return False
    return True


def upload(
    store: Store,
    device: Device,
    ready: list[Activity],
    replacing: list[Activity],
    period: tuple[date, date],
) -> list[Activity]:
    """
    Log in to Garmin Connect, send the rides, and return those Garmin took as new.

    Each upload is recorded as soon as it succeeds. If one fails, the number
    of rides that made it is printed and the error is raised again for
    ``main()`` to report; the next run continues with the ride that failed,
    and removes the copies of the rides that did get through.

    Only the rides Garmin took as new are returned, because only those are
    passed on to intervals.icu and leave a copy there to wait for.
    """
    garmin = GarminConnect(state_dir() / "garmin-tokens")
    garmin.login(ask_credentials, ask_mfa_code)
    console.print()
    on_garmin = garmin.uploads(*period, device.unit_id) if replacing else []
    new: list[Activity] = []
    uploaded = 0
    try:
        for ride in ready:
            is_new, note = send(garmin, store, ride, on_garmin, replacing)
            uploaded += 1
            if is_new:
                new.append(ride)
            console.print(
                f"  [green]✓[/] {ride.start:%Y-%m-%d}  {escape(ride.name)}{note}"
            )
    except GarminError, KeyboardInterrupt:
        console.print(
            f"\n  [yellow]Stopped after {uploaded} of {count(len(ready), 'ride')}; "
            "run again for the rest.[/]"
        )
        raise
    console.print(
        f"\n  [green]✓[/] {count(uploaded, 'ride')} on Garmin Connect → "
        "https://connect.garmin.com/modern/activities"
    )
    return new


def send(
    garmin: GarminConnect,
    store: Store,
    ride: Activity,
    on_garmin: list[Uploaded],
    replacing: list[Activity],
) -> tuple[bool, str]:
    """
    Upload one ride, after deleting its old version if it is being replaced.

    Returns whether Garmin took the ride as new, and the remark to print
    behind its name. A ride that is replaced is taken out of the record
    between the two steps, so that it counts as not uploaded should the
    upload fail after the deletion went through.
    """
    replaced = False
    if store.is_uploaded(ride):
        old = find_upload(on_garmin, ride.start_utc)
        if old:
            garmin.delete(old.id)
            replaced = True
        store.forget(ride)
    result = garmin.upload(store.converted(ride))
    store.mark_uploaded(ride, result)
    if result.status != DUPLICATE:
        return True, "  [dim]replaced[/]" if replaced else ""
    if ride in replacing:
        # Its old version was not found among this device's activities, yet
        # Garmin has the ride.
        return (
            False,
            "  [yellow]not replaced: Garmin Connect kept the version it has[/]",
        )
    return False, "  [dim]was already there[/]"


def remove_copies(
    client: Client, copies: list[Activity], expected: list[Activity]
) -> None:
    """
    Delete Garmin's copies from intervals.icu, and name the ones still missing.

    A copy that has not arrived cannot be deleted yet. It is named, not
    forgotten: the next run finds it in the activity list.
    """
    console.print()
    for copy in copies:
        client.delete_activity(copy.id)
        console.print(
            f"  [green]✓[/] {copy.start:%Y-%m-%d}  "
            "Garmin's copy removed from intervals.icu"
        )
    back = {copy.start for copy in copies}
    late = [ride for ride in expected if ride.start not in back]
    if late:
        console.print(
            f"  [yellow]{count(len(late), 'copy', 'copies')} not back from Garmin "
            "Connect yet; "
            "the next run removes them.[/]"
        )
    console.print()


def question(
    ready: list[Activity], copies: list[Activity], replacing: list[Activity]
) -> str:
    """
    The one question a run asks, naming everything a yes sets in motion.

    Uploading and deleting are confirmed together. The copies only exist
    because of the uploads, and a ride that is uploaded while its copy stays
    would leave intervals.icu counting it twice. A replacement is named as
    what it is on the Garmin side: the old version there is deleted for good.
    """
    steps = []
    if ready:
        step = f"upload {count(len(ready), 'ride')} to Garmin Connect"
        if replacing:
            step += f", deleting {count(len(replacing), 'old version')} there first,"
        steps.append(step)
    if copies:
        steps.append(
            f"delete {count(len(copies), 'copy', 'copies')} from intervals.icu"
        )
    sentence = " and ".join(steps).removesuffix(",")
    return sentence[0].upper() + sentence[1:] + "?"


if __name__ == "__main__":
    main()
