"""
Rewrite a Karoo FIT file so it identifies as a Garmin device, and check the result.

Garmin Connect only counts an activity towards Training Status, load and badges
when its FIT file names a Garmin device it knows: the product id and the unit id
have to belong together. Everything else in the file stays as the Karoo wrote it.
"""

from copy import deepcopy
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
lazy from pathlib import Path

from fit_file_faker.fit_editor import FitEditor
from fit_file_faker.vendor.fit_tool.data_message import DataMessage
from fit_file_faker.vendor.fit_tool.fit_file import FitFile
from fit_file_faker.vendor.fit_tool.profile.messages.session_message import (
    SessionMessage,
)
from fit_file_faker.vendor.fit_tool.profile.messages.sport_message import (
    SportMessage,
)
from fit_file_faker.vendor.fit_tool.profile.profile_type import (
    GarminProduct,
    SubSport,
)
from garmin_fit_sdk import Decoder, Stream

from .errors import FitError

GARMIN = 1  # FIT manufacturer id

# The messages that carry the ride itself. They must survive the rewrite untouched.
RIDE_DATA = ("record_mesgs", "lap_mesgs")

# What a sub sport reads as when the file says nothing: no value, or "generic",
# which is the Karoo's way of saying nothing. fit_tool hands the value back as
# a bare number, though it promises the enum, so both spellings are listed.
NO_SUB_SPORT = (None, SubSport.GENERIC, SubSport.GENERIC.value)

# Products newer than the FIT profile that fit-file-faker ships.
NEWER_PRODUCTS = {4440: "Edge 1050"}


@dataclass(frozen=True)
class Device:
    """
    The Garmin device the rides are attributed to.

    ``unit_id`` is what Garmin calls "Unit ID" in the device's About screen. The
    FIT format stores it in the field named ``serial_number``, which is not the
    serial number printed on the box.
    """

    product: int
    unit_id: int
    software_version: int | None = None  # FIT notation: 3133 is firmware 31.33

    @property
    def name(self) -> str:
        """
        The model name for the preview, e.g. "Edge 1050".

        The name comes from the FIT profile that fit-file-faker ships, which
        lags behind Garmin's releases, so newer models are looked up in
        ``NEWER_PRODUCTS`` first. An id neither of them knows is shown as a
        number and not refused: Garmin Connect is the judge of whether a
        product id is valid, not this table.
        """
        if self.product in NEWER_PRODUCTS:
            return NEWER_PRODUCTS[self.product]
        try:
            return GarminProduct(self.product).name.replace("_", " ").title()
        except ValueError:
            return f"product {self.product}"


@dataclass(frozen=True)
class Additions:
    """
    What a Karoo leaves out of its file and Garmin Connect does not work out.

    An Edge writes the calories, the work done and the kind of cycling into the
    session of its files, and Garmin Connect shows what it finds there. The
    Karoo writes none of the three, so a rewritten ride would arrive without
    calories and as plain "cycling". The values come from intervals.icu, which
    computed them from the same file; each one that is None is left out.
    """

    calories: int | None = None  # kcal
    work: int | None = None  # joules
    sub_sport: str | None = None  # name in the FIT profile, e.g. "indoor_cycling"

    def for_session(self) -> dict:
        """
        The additions as they read in a decoded session, without the unset ones.

        The keys are the names Garmin's decoder gives these fields. That lets
        ``check()`` compare a decoded session with the original plus these.
        """
        named = {
            "total_calories": self.calories,
            "total_work": self.work,
            "sub_sport": self.sub_sport,
        }
        return {name: value for name, value in named.items() if value is not None}


def convert(
    original: Path, output: Path, device: Device, additions: Additions = Additions()
) -> None:
    """
    Write a copy of ``original`` to ``output`` that names ``device`` as its recorder.

    The copy also gets the ``additions``, where the original has nothing in
    their place. A value the recording device wrote itself is never replaced.

    The copy is first written next to ``output`` under a ``.part`` name and only
    moved into place once it has passed ``check()``. A file found at ``output``
    is therefore always safe to upload, also after a crash or Ctrl-C in the
    middle of the work.

    Every way this can fail raises ``FitError``: bytes that are no FIT file, a
    file FitEditor cannot handle, and a copy that does not pass the check. The
    original is never modified.
    """
    try:
        source = FitFile.from_file(str(original))
    except Exception as exc:  # fit_tool raises whatever the broken bytes trip over
        msg = f"{original.name} is not a readable FIT file: {exc}"
        raise FitError(msg) from exc

    # FitEditor reads four attributes off a fit-file-faker profile; nothing else
    # of that tool's configuration is involved.
    editor = FitEditor(
        SimpleNamespace(
            manufacturer=GARMIN,
            device=device.product,
            serial_number=device.unit_id,
            software_version=device.software_version,
        )
    )
    draft = output.with_name(output.name + ".part")
    try:
        try:
            _add(source, additions)
            written = editor.edit_fit(source, output=draft)
        except (
            Exception
        ) as exc:  # a file shaped unlike the ones FitEditor was written for
            msg = f"{original.name} could not be rewritten: {exc}"
            raise FitError(msg) from exc
        if written is None:
            msg = f"{original.name} could not be rewritten."
            raise FitError(msg)
        check(original, draft, device, additions)
        draft.replace(output)
    finally:
        draft.unlink(missing_ok=True)


def _add(source: FitFile, additions: Additions) -> None:
    """
    Put the additions into the session, and the sub sport into the sport message.

    fit_tool ties a parsed message to the field list of the file it came from,
    and a field that list does not have cannot be set. So the two messages are
    built anew with every value they had, and the new values are set on those.
    """
    wanted = additions.for_session()
    if not wanted:
        return
    sub_sport = SubSport[additions.sub_sport.upper()] if additions.sub_sport else None
    for record in source.records:
        if not isinstance(record.message, SessionMessage | SportMessage):
            continue
        message = record.message = _rebuilt(record.message)
        if isinstance(message, SessionMessage):
            if additions.calories is not None and message.total_calories is None:
                message.total_calories = additions.calories
            if additions.work is not None and message.total_work is None:
                message.total_work = additions.work
        if sub_sport is not None and message.sub_sport in NO_SUB_SPORT:
            message.sub_sport = sub_sport


def _rebuilt[M: DataMessage](message: M) -> M:
    """
    A fresh message of the same kind and values that can take further fields.

    Fields without a value are skipped, and developer fields are copied as
    they are. The values are set in their encoded form, past validation, so
    the new message holds exactly what the file had.
    """
    fresh = type(message)()
    fresh.developer_fields = deepcopy(message.developer_fields)
    targets = {field.field_id: field for field in fresh.fields}
    for field in message.fields:
        if not field.encoded_values or all(
            value is None for value in field.encoded_values
        ):
            continue
        target = targets[field.field_id]
        for index, value in enumerate(field.encoded_values):
            target.set_encoded_value(index, value, check_validity=False)
    return fresh


def check(
    original: Path, converted: Path, device: Device, additions: Additions = Additions()
) -> None:
    """
    Raise FitError unless ``converted`` is ``original`` plus device and additions.

    Three things are verified. The file id has to name exactly the
    manufacturer, product and unit id that were asked for, because FitEditor
    silently leaves files from manufacturers it does not know as they are, and
    such a file would upload fine but count for nothing. The records and laps
    have to be equal to the original's, message for message, since they are
    the ride. And the session has to be the original's plus the additions and
    nothing else, so that rebuilding it cannot have dropped or bent a value.

    The messages that say who recorded the ride are expected to differ and
    are not compared.
    """
    before, after = _decode(original), _decode(converted)

    file_id = (after.get("file_id_mesgs") or [{}])[0]
    identity = (
        file_id.get("manufacturer"),
        file_id.get("product"),
        file_id.get("serial_number"),
    )
    if identity != ("garmin", device.product, device.unit_id):
        # FitEditor leaves files from manufacturers it does not know alone.
        msg = (
            f"{original.name} still identifies as {identity[0]} product {identity[1]} "
            "after the rewrite; "
            "is it really a Karoo file?"
        )
        raise FitError(msg)
    for kind in RIDE_DATA:
        if before.get(kind) != after.get(kind):
            msg = f"{original.name}: the rewrite changed the ride data ({kind})."
            raise FitError(msg)

    session = (before.get("session_mesgs") or [{}])[0]
    # An addition only lands where the original said nothing, or said "generic".
    added = {
        k: v
        for k, v in additions.for_session().items()
        if session.get(k) in (None, "generic")
    }
    if (after.get("session_mesgs") or [{}])[0] != {**session, **added}:
        msg = f"{original.name}: the rewrite changed the ride data (session_mesgs)."
        raise FitError(msg)


def _decode(path: Path) -> dict[str, Any]:
    """
    Decode a FIT file into the Garmin SDK's dictionary of message lists.

    Garmin's own decoder reads the file, on purpose a different library than
    the one that wrote it: a copy only counts as good when the format's owner
    can read it back. The integrity check and the read each get a fresh
    stream, so neither depends on where the other left it.

    A file that fails the integrity check, or decodes with errors, raises
    ``FitError``.
    """
    if not Decoder(Stream.from_file(str(path))).check_integrity():
        msg = f"{path.name} is not an intact FIT file."
        raise FitError(msg)
    messages, errors = Decoder(Stream.from_file(str(path))).read(
        merge_heart_rates=False
    )
    if errors:
        msg = f"{path.name} cannot be decoded: {errors[0]}"
        raise FitError(msg)
    return dict(messages)
