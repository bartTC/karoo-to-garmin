# karoo-to-garmin

Uploads the rides a [Hammerhead Karoo](https://www.hammerhead.io) recorded to
[Garmin Connect](https://connect.garmin.com), so they count there: for Training
Status, training load, badges and everything else Garmin only does for rides
from its own devices.

The rides come from [intervals.icu](https://intervals.icu), where the Karoo
already sends them. Each one is rewritten to name a Garmin device you own as
its recorder, then uploaded.

```
just run
```

## How it works

```
   Karoo
     │  the ride arrives through Hammerhead's own sync
     ▼
┌──────────────────┐                                  ┌──────────────────┐
│  intervals.icu   │ ── 1. list rides, fetch FIT ───▶ │ karoo-to-garmin  │
│                  │                                  │                  │
│  Karoo original  │ ◀── 6. delete Garmin's copy ──── │ 2. rewrite device│
│  + Garmin's copy │                                  │ 3. check the copy│
└──────────────────┘                                  └──────────────────┘
          ▲                                                    │
          │ 5. passes the ride on,                             │ 4. upload
          │    seconds to hours later                          ▼
          │                                           ┌──────────────────┐
          └────────────────────────────────────────── │  Garmin Connect  │
                                                      │ Training Status, │
                                                      │ load, badges     │
                                                      └──────────────────┘
```

1. The Karoo rides are read from intervals.icu, each with the FIT file exactly
   as the Karoo wrote it.
2. A copy of the file is made that names your Garmin device as its recorder.
3. The copy is checked against the original before it may leave the machine.
4. It is uploaded to Garmin Connect, which then counts the ride.
5. Garmin passes every new activity on to connected services. So the ride
   comes back to intervals.icu, now twice there.
6. Garmin's copy is deleted from intervals.icu again. The Karoo original stays.

## What it looks like

```
❯ just run

╭────────────────────── intervals.icu → Garmin Connect ──────────────────────╮
│ Karoo rides 2026-07-05 to 2026-10-03                                       │
╰────────────────────────────────────────────────────────────────────────────╯
  Recorded as: Garmin Edge 1050 · unit 3000000001 · firmware 31.33

 #  Date            Start  Ride             Type  Distance  Moving
 1  Mon 2026-09-28  17:30  Evening Ride     Ride   31.4 km  1:22 h
 2  Wed 2026-09-30  18:05  Threshold 3 x 8  Ride   28.0 km  1:01 h
 3  Thu 2026-10-01  15:40  Endurance ride   Ride   52.3 km  2:14 h
 4  Sat 2026-10-03  09:30  Morning Ride     Ride   74.9 km  3:10 h
  4 to upload · 30 already uploaded · files in fit/garmin

  Garmin Connect sends each ride back to intervals.icu. Those copies are deleted there again.
  Upload 4 rides to Garmin Connect? [y/n] (n):
```

Only rides the Karoo recorded are listed. Whatever a Garmin device recorded is
on Garmin Connect already and is never touched.

## Setup

You need [uv](https://docs.astral.sh/uv/) and [just](https://just.systems).
`uv` installs Python and the dependencies on the first run.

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

## Try it with one ride first

An Edge computes Training Effect and load itself and writes them into its
files; the Karoo does not. Garmin Connect fills them in for a rewritten ride:
with an Edge 1050 as the device, a ride uploaded in November 2026 came out
with aerobic and anaerobic Training Effect and a load value. Garmin can change
that, so upload a single ride, look at it on Garmin Connect, and only then
send the rest:

```
just run --since 2026-10-03     # one day, one ride
just run                        # everything else from the last 90 days
```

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

## What gets changed in a ride

Three places in the FIT file say who recorded it, and they are rewritten from
"Hammerhead Karoo" to your Garmin device: the file id, the file creator, and
the device entry of the recorder itself. Sensors, records, laps, the session
and the Karoo's own data fields stay as they are.
[FIT File Faker](https://github.com/jat255/Fit-File-Faker) does the rewriting.

Each copy is checked before it may be uploaded. It has to be an intact FIT
file, name the new device, and hold exactly the records, laps and session of
the original. A ride that fails is skipped and reported, the others still go.

Not changed: the sport. The Karoo writes plain "cycling", so a gravel ride or a
trainer session arrives on Garmin Connect as an ordinary ride.

## The copy Garmin sends back

Garmin Connect hands every new activity to the services connected to the
account. A ride uploaded here therefore shows up in intervals.icu a second
time, and its training load would be counted twice. intervals.icu cannot tell
these rides from the activities a Garmin device really recorded, and those
should keep arriving. So the copy is deleted.

After an upload the run waits up to a minute for the copies and removes them.
Garmin is usually seconds behind, but sometimes hours. For that there is

```
just cleanup
```

which uploads nothing and only looks for copies to delete. A normal `just run`
does the same sweep on the way.

A copy is an activity that came from Garmin Connect and starts in the very
same second as a Karoo ride. The rewritten file keeps the Karoo's timestamps,
so its copy matches exactly; an activity a Garmin device recorded itself does
not. The Karoo original is never deleted, and a Garmin activity whose Karoo
original is gone is left alone.

Where no copy can come, nothing is waited for. The tool reads from
intervals.icu whether the account takes activities from Garmin Connect at all,
and which types. That second setting is also a way to keep the copies from
arriving in the first place: leave the cycling types out of what intervals.icu
takes from Garmin, and no ride comes back. The price is that a ride recorded
on a Garmin device no longer reaches intervals.icu either.

Strava gets the ride from Garmin as well, but recognises it as a duplicate on
its own.

## Files

```
fit/original/2026-10-03_i12345678.fit   as the Karoo recorded it
fit/garmin/2026-10-03_i12345678.fit     the copy for Garmin Connect
fit/uploaded.json                        which rides are done
```

A ride is uploaded once. `uploaded.json` remembers it, and a ride Garmin
Connect already has (say, imported by hand) is recognised there and counted as
done. A run that stops halfway picks up with the next ride.

The copies are made once. After changing the device in `.env`, delete
`fit/garmin/` so they are made again.

## Usage

```
just run                          # preview, then ask before uploading
just check                        # preview, never upload
just run --since 2026-09-01       # look further back than 90 days
just run --yes                    # upload without asking
just cleanup                      # only delete the copies Garmin sent back
```

| Flag | Default | Meaning |
| ---- | ------- | ------- |
| `--since` | 90 days ago | Oldest ride to look at, as `YYYY-MM-DD` |
| `--until` | today | Newest ride to look at |
| `--dir` | `./fit` | Where the FIT files are kept |
| `--api-key` | `$INTERVALS_ICU_API_KEY` | Your intervals.icu API key |
| `--dry-run` | | Fetch and rewrite the rides, never upload or delete |
| `--cleanup` | | Upload nothing; only delete the copies Garmin sent back |
| `--yes` | | Skip the confirmation prompt |

`--yes` without a terminal only works once a token is saved, or when Garmin
does not ask for a one-time code.

## Development

```
just test         # run the suite with coverage
just coverage     # the same, as a browsable HTML report
```

The tests never reach intervals.icu or Garmin Connect; both are replaced by
stand-ins, and the Karoo files are built on the spot.

## License

MIT
