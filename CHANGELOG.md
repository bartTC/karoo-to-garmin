# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

Nothing has been released yet. This is what the first release, 0.1.0, will
contain.

### Added

- Find the rides a Hammerhead Karoo recorded in an intervals.icu account, by
  default over the last 90 days (`--since`, `--until`). Activities from Garmin
  devices are never touched; they are on Garmin Connect already.
- Download each ride's original FIT file and write a copy that names a Garmin
  device as its recorder: product id, Unit ID and firmware version, set through
  `GARMIN_PRODUCT_ID` (default 4440, the Edge 1050), `GARMIN_UNIT_ID` and
  `GARMIN_SOFTWARE_VERSION`.
- Every copy is checked before it may be uploaded: it has to be an intact FIT
  file, carry the new device, and hold exactly the records, laps and session
  of the original.
- Preview of the rides to upload, then a confirmation prompt; `--dry-run` and
  `--yes`. `just today` uploads the day's rides without asking.
- Upload to Garmin Connect. The login comes from `GARMIN_EMAIL` and
  `GARMIN_PASSWORD` or is typed in; the one-time code is always asked for and
  never stored. After the first login a saved token is used instead.
- No credential has to be kept in a file: a missing intervals.icu API key,
  Garmin email or Garmin password is asked for in the terminal, with a note on
  where to find it.
- A ride is uploaded once: uploads are recorded in `fit/uploaded.json`, and a
  ride Garmin Connect already has counts as done. A run that stops halfway
  resumes with the next ride.
- Garmin Connect passes each uploaded ride on to intervals.icu, where it would
  count twice. That copy is deleted again: a run waits up to a minute for it
  after the upload, and removes copies left from earlier runs on the way.
  `--cleanup` (`just cleanup`) uploads nothing and only does this, for the
  times Garmin delivers hours late. A copy is a Garmin activity that starts in
  the same second as a Karoo ride; the Karoo original is never deleted.
- No waiting for copies that cannot come: a run reads from intervals.icu
  whether the account takes activities from Garmin Connect, and which types,
  and skips the wait when no ride would be sent back.
- The copy gets what a Karoo leaves out of its files and Garmin Connect does
  not work out: the calories and the work intervals.icu has for the ride, and
  the kind of cycling, taken from the activity type in intervals.icu (gravel,
  mountain bike, …) or its trainer flag (indoor). A value the file already
  has is kept.
- `--replace` (`just replace`) uploads the rides of a period again. The
  version on Garmin Connect is deleted first; it is found among the activities
  of the configured device by its start time, and the run stops when that is
  not unambiguous.
- The copy for Garmin is made anew on every run, so it always carries the
  current device and what intervals.icu says about the ride.
- `just run`, `just check`, `just replace` and `just cleanup` start it
  through `uv`, which installs what is needed on first use.
- Python 3.15 is required.
