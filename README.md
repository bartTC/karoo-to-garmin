# karoo-to-garmin

Uploads the rides a [Hammerhead Karoo](https://www.hammerhead.io) recorded to
[Garmin Connect](https://connect.garmin.com), so they count there: for Training
Status, training load, badges and everything else Garmin only does for rides
from its own devices.

The rides come from [intervals.icu](https://intervals.icu), where the Karoo
already sends them. Each one is copied, the copy names a Garmin device you own
as its recorder and gets the calories the Karoo leaves out, and then it is
uploaded.

```
just run
```

## How it works

```
   Karoo
     │  the ride arrives through Hammerhead's own sync
     ▼
┌──────────────────┐                                ┌──────────────────────────┐
│  intervals.icu   │ ── 1. list rides, fetch FIT ─▶ │     karoo-to-garmin      │
│                  │                                │                          │
│  Karoo original  │ ◀── 6. delete Garmin's copy ── │ 2. copy the FIT file     │
│  + Garmin's copy │                                │    · name your Garmin    │
└──────────────────┘                                │    · add calories, work  │
          ▲                                         │    · set kind of cycling │
          │                                         │ 3. check the copy        │
          │ 5. passes the ride on,                  └──────────────────────────┘
          │    seconds to hours later                             │
          │                                                       │ 4. upload
          │                                                       ▼
          │                                         ┌──────────────────────────┐
          └──────────────────────────────────────── │      Garmin Connect      │
                                                    │ Training Status, load,   │
                                                    │ badges                   │
                                                    └──────────────────────────┘
```

1. The Karoo rides are read from intervals.icu: each FIT file exactly as the
   Karoo wrote it, and what intervals.icu knows about the ride.
2. A copy of the file is made. It names your Garmin device as its recorder,
   and gets the calories, the work and the kind of cycling the Karoo left out.
3. The copy is checked against the original before it may leave the machine.
4. It is uploaded to Garmin Connect, which then counts the ride.
5. Garmin passes every new activity on to connected services. So the ride
   comes back to intervals.icu, now twice there.
6. Garmin's copy is deleted from intervals.icu again. The Karoo original stays.

## What reaches Garmin Connect

The copy holds the whole ride as the Karoo recorded it. One thing in it is
changed and three are added. What a Karoo does not record at all cannot be
made up for.

| | What | In the copy for Garmin Connect |
| --- | --- | --- |
| Copied | GPS, elevation, power, heart rate, cadence, temperature | every recorded point, unchanged |
| Copied | Left/right balance | unchanged |
| Copied | Laps | unchanged |
| Copied | Sensors and the Karoo's own data fields | unchanged |
| Changed | Recording device | your Garmin device in place of "Hammerhead Karoo" |
| Added | Calories | from intervals.icu; the Karoo file has none |
| Added | Work (kJ) | from intervals.icu; the Karoo file has none |
| Added | Kind of cycling (gravel, indoor, …) | from intervals.icu; the Karoo file says plain "cycling" |
| Left to Garmin | Training Effect, load | not in the file; Garmin Connect works them out |
| Missing | Cycling dynamics (power phase, platform centre offset, seated and standing time) | the Karoo does not record them |
| Missing | Respiration rate | the Karoo does not record it |
| Missing | The ride's name | not sent; Garmin Connect names the ride itself |

An Edge writes all of this into its files itself. The original file stays as
it is, on intervals.icu and on your disk; only the copy is changed.

### The device

Three places in the FIT file say who recorded it, and they are rewritten from
"Hammerhead Karoo" to your Garmin device: the file id, the file creator, and
the device entry of the recorder itself.
[FIT File Faker](https://github.com/jat255/Fit-File-Faker) does the rewriting.

### Calories and work

Garmin Connect does not work out calories for an uploaded ride; it shows what
the file says. So the calories and the work intervals.icu has for the ride are
written into the session, unless the file has its own.

### Kind of cycling

The kind of cycling follows the activity type in intervals.icu: a Gravel Ride
becomes gravel cycling, a Mountain Bike Ride mountain biking, and so on. A
ride that intervals.icu knows to be on a trainer becomes indoor cycling. A
plain Ride stays plain cycling. Set the type in intervals.icu before the
upload if it matters to you.

### The check before the upload

Each copy is checked before it may be uploaded. It has to be an intact FIT
file, name the new device, hold exactly the records and laps of the original,
and a session that is the original's plus those additions. A ride that fails
is skipped and reported, the others still go.

## What it looks like

```
❯ just run

╭────────────────────── intervals.icu → Garmin Connect ──────────────────────╮
│ Karoo rides 2026-07-05 to 2026-10-03                                       │
╰────────────────────────────────────────────────────────────────────────────╯
  Recorded as: Garmin Edge 1050 · unit 3000000001 · firmware 31.33

 #  Date            Start  Ride             Sport           Distance  Moving  kcal
 1  Mon 2026-09-28  17:30  Evening Ride     Cycling          31.4 km  1:22 h   790
 2  Wed 2026-09-30  18:05  Threshold 3 x 8  Indoor cycling   28.0 km  1:01 h   640
 3  Thu 2026-10-01  15:40  Endurance ride   Cycling          52.3 km  2:14 h  1180
 4  Sat 2026-10-03  09:30  Morning Ride     Gravel cycling   74.9 km  3:10 h  1905
  4 to upload · 30 already uploaded · files in fit/garmin

  Garmin Connect sends each ride back to intervals.icu. Those copies are deleted there again.
  Upload 4 rides to Garmin Connect? [y/n] (n):
```

Only rides the Karoo recorded are listed. Whatever a Garmin device recorded is
on Garmin Connect already and is never touched.

## Requirements

- [uv](https://docs.astral.sh/uv/), which runs the tool and installs its
  dependencies
- [just](https://just.systems), for the commands below

## Setup

Copy `.env.example` to `.env` and fill in what you want to keep in a file.
Only `GARMIN_UNIT_ID` has to be there. The API key and the Garmin login are
asked for in the terminal when they are missing, and what you type is not
stored.

```
INTERVALS_ICU_API_KEY=your_key_here
GARMIN_UNIT_ID=3000000001
GARMIN_PRODUCT_ID=4440
GARMIN_SOFTWARE_VERSION=3133
GARMIN_EMAIL=you@example.com
GARMIN_PASSWORD=your_password
```

- **`INTERVALS_ICU_API_KEY`** sits at the bottom of
  <https://intervals.icu/settings>. Optional: leave it out and you are asked
  for it on every run.
- **`GARMIN_UNIT_ID`** is the Unit ID of a Garmin device you own. In the Garmin
  Connect app: Devices → your device → System → About. It is not the serial
  number on the box. The FIT file of any ride that device recorded has it too,
  in the `serial_number` field of the first message.
- **`GARMIN_PRODUCT_ID`** has to be the model that Unit ID belongs to. `4440` is
  the Edge 1050 and the default.
- **`GARMIN_SOFTWARE_VERSION`** is the firmware, written without the dot:
  `3133` for 31.33. Optional.
- **`GARMIN_EMAIL`** and **`GARMIN_PASSWORD`** are optional. Whichever is
  missing or empty is asked for in the terminal on the first login, so you can
  keep both out of the file.

## Commands

| Command | What it does |
| --- | --- |
| `just run` | Lists the Karoo rides that are not on Garmin Connect yet, asks, uploads them, and deletes the copies Garmin sends back to intervals.icu |
| `just today` | Like `just run`, but only for today's rides and without asking |
| `just check` | Shows the same list and makes the copies, but uploads and deletes nothing |
| `just replace` | Uploads the rides of a period again; the version on Garmin Connect is deleted first |
| `just cleanup` | Uploads nothing; only deletes the copies Garmin sent back to intervals.icu |

All of them take the same flags (`just today` sets `--since`, `--until` and
`--yes` itself):

| Flag | Default | Meaning |
| ---- | ------- | ------- |
| `--since` | 90 days ago | Oldest ride to look at, as `YYYY-MM-DD` |
| `--until` | today | Newest ride to look at |
| `--dir` | `./fit` | Where the FIT files are kept |
| `--api-key` | `$INTERVALS_ICU_API_KEY` | Your intervals.icu API key |
| `--yes` | | Skip the confirmation prompt |

```
just run                                             # the last 90 days
just run --since 2026-10-03 --until 2026-10-03       # a single day
just replace --since 2026-10-01 --until 2026-10-07   # one week, again
just run --yes                                       # without asking
```

`--yes` without a terminal only works once a token is saved, or when Garmin
does not ask for a one-time code.

### `just run`

A ride is uploaded once. `fit/uploaded.json` remembers it, and a ride Garmin
Connect already has is recognised there and counted as done. A run that stops
halfway picks up with the next ride.

Start with a single day. Look at the ride on Garmin Connect, see that it
counts, and then send the rest.

### `just replace`

Garmin Connect keeps the first version of a ride it was given. To send a new
one, e.g. after changing the activity type in intervals.icu, the old one has
to go first. `just replace` does both for every ride of the period that was
uploaded before. Rides that were never uploaded go up as usual.

Deleting on Garmin Connect is final. Whatever was changed on the activity
there, such as its name, notes or gear, is gone with it.

The old version is found by its start time, among the activities Garmin
attributes to your device. Nothing recorded on another device can be picked.
If the device itself recorded something starting within the same few seconds,
the run stops and asks you to delete the right one by hand.

### `just cleanup`

Garmin Connect hands every new activity to the services connected to the
account. A ride uploaded here therefore shows up in intervals.icu a second
time, and its training load would be counted twice. So the copy is deleted.

`just run` and `just replace` wait up to a minute for the copies and remove
them. Garmin is usually seconds behind, but sometimes hours. `just cleanup`
is for those: it only looks for copies and deletes them.

A copy is an activity that came from Garmin Connect and starts in the very
same second as a Karoo ride. An activity a Garmin device recorded itself does
not, so it is never deleted. Neither is the Karoo original.

Where no copy can come, nothing is waited for: the tool reads from
intervals.icu whether the account takes rides from Garmin Connect at all.
Strava gets the ride from Garmin as well, but recognises it as a duplicate on
its own.

## The Garmin login

Garmin has no official way to upload activities. This uses
[python-garminconnect](https://github.com/cyberjunky/python-garminconnect),
which talks to Garmin Connect the way Garmin's phone app does.

- The password is read from `.env` or typed in, and never written anywhere.
- Garmin sends the one-time code by email at the moment of the login, and it
  is only good for a short while. So it is asked for in the terminal right
  then, and never stored.
- After the first login a token is saved to
  `~/.local/state/karoo-to-garmin/garmin-tokens/` (or `$XDG_STATE_HOME`). Later
  runs log in with it, so Garmin usually asks for neither password nor code
  again. Delete the folder to log out.
- Garmin blocks an account for a while after too many logins (HTTP 429). The
  saved token is what keeps the number of logins down. If the block hits
  anyway, the run stops, and waiting is the only fix.

Garmin can change its login at any time, and has before. Naming a device that
did not record the ride is also not what Garmin's terms have in mind. Use it
for your own account and your own device.

## Files

```
fit/original/2026-10-03_i12345678.fit   as the Karoo recorded it
fit/garmin/2026-10-03_i12345678.fit     the copy for Garmin Connect
fit/uploaded.json                        which rides are done
```

The original is downloaded once. The copy is made anew on every run, with the
device from `.env` and what intervals.icu says about the ride at that moment.

## Development

```
just test         # everything: ruff, ty, then the test suite
just pytest       # only the test suite, with coverage
just lint         # ruff with every rule switched on, and the formatting
just types        # the type check with ty
just coverage     # the suite's coverage as a browsable HTML report
```

The tests never reach intervals.icu or Garmin Connect; both are replaced by
stand-ins, and the Karoo files are built on the spot.

## License

MIT
