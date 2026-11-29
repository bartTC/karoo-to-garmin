"""Where the FIT files live, and the record of which rides have been uploaded."""

import json
from datetime import datetime
lazy from pathlib import Path

lazy from .garmin import Upload
lazy from .intervals import Activity


class Store:
    """
    A working directory with the originals, the rewritten copies and the record.

        fit/original/2026-10-03_i12345678.fit   as the Karoo recorded it
        fit/garmin/2026-10-03_i12345678.fit     the copy that goes to Garmin Connect
        fit/uploaded.json                        which rides are done

    The record only saves a round trip: Garmin Connect recognises a ride it
    already has, so losing the file costs one harmless duplicate answer per ride.
    It is read once, when the store is created.
    """

    def __init__(self, root: Path) -> None:
        """
        Open the working directory and read the record of uploads, if there is one.

        Nothing is created here. The directory and the record appear when the
        first file is written.
        """
        self.root = root
        self.record = root / "uploaded.json"
        self._uploaded: dict[str, dict] = (
            json.loads(self.record.read_text(encoding="utf-8"))
            if self.record.exists()
            else {}
        )

    def original(self, ride: Activity) -> Path:
        """
        Where the ride's file is kept as the Karoo recorded it.

        The file is never changed after the download, so a copy for another
        device can be made from it later without asking intervals.icu again.
        """
        return self.root / "original" / ride.filename

    def converted(self, ride: Activity) -> Path:
        """
        Where the ride's copy for Garmin Connect is kept.

        ``fit.convert()`` only puts a file here after it has passed the check,
        so a file that exists at this path is ready to upload.
        """
        return self.root / "garmin" / ride.filename

    def is_uploaded(self, ride: Activity) -> bool:
        """
        Whether the record says this ride has been sent.

        This looks at the local record only; Garmin Connect is not asked. A
        ride deleted there afterwards still counts as uploaded until its entry
        is removed from ``uploaded.json``.
        """
        return ride.id in self._uploaded

    def mark_uploaded(self, ride: Activity, upload: Upload) -> None:
        """
        Record the ride right away, so an interrupted run resumes where it stopped.

        The whole record is rewritten after every single upload. That is cheap
        for a few hundred rides, and it means a run that dies on ride twenty
        still knows about the nineteen before it. The new version is written
        beside the old one and then moved over it, so an interruption during
        the write cannot leave a half-written record behind.
        """
        self._uploaded[ride.id] = {
            "date": ride.start.isoformat(),
            "name": ride.name,
            "status": upload.status,
            "garmin_activity_id": upload.activity_id,
            "uploaded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self._save()

    def forget(self, ride: Activity) -> None:
        """
        Take the ride out of the record, because it is no longer on Garmin Connect.

        This is called between deleting a ride there and uploading it again.
        Should the upload then fail, the next run sees the ride as not
        uploaded and sends it, where otherwise it would be missing on Garmin
        and counted as done here.
        """
        self._uploaded.pop(ride.id, None)
        self._save()

    def _save(self) -> None:
        """
        Write the record to disk in one step.

        The new version is written beside the old one and then moved over it,
        so an interruption during the write cannot leave half a record behind.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        draft = self.record.with_name(self.record.name + ".part")
        draft.write_text(
            json.dumps(self._uploaded, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        draft.replace(self.record)
