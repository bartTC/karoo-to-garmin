"""Rewrite a Karoo FIT file so it identifies as a Garmin device, and check the result.

Garmin Connect only counts an activity towards Training Status, load and badges
when its FIT file names a Garmin device it knows: the product id and the unit id
have to belong together. Everything else in the file stays as the Karoo wrote it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from fit_file_faker.fit_editor import FitEditor
from fit_file_faker.vendor.fit_tool.fit_file import FitFile
from fit_file_faker.vendor.fit_tool.profile.profile_type import GarminProduct
from garmin_fit_sdk import Decoder, Stream

from .errors import FitError

GARMIN = 1  # FIT manufacturer id

# The messages that carry the ride itself. They must survive the rewrite untouched.
RIDE_DATA = ("record_mesgs", "lap_mesgs", "session_mesgs")

# Products newer than the FIT profile that fit-file-faker ships.
NEWER_PRODUCTS = {4440: "Edge 1050"}


@dataclass(frozen=True)
class Device:
    """The Garmin device the rides are attributed to.

    ``unit_id`` is what Garmin calls "Unit ID" in the device's About screen. The
    FIT format stores it in the field named ``serial_number``, which is not the
    serial number printed on the box.
    """

    product: int
    unit_id: int
    software_version: int | None = None  # FIT notation: 3133 is firmware 31.33

    @property
    def name(self) -> str:
        """The model name for the preview, e.g. "Edge 1050".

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


def convert(original: Path, output: Path, device: Device) -> None:
    """Write a copy of ``original`` to ``output`` that names ``device`` as its recorder.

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
        raise FitError(f"{original.name} is not a readable FIT file: {exc}") from exc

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
            written = editor.edit_fit(source, output=draft)
        except Exception as exc:  # a file shaped unlike the ones FitEditor was written for
            raise FitError(f"{original.name} could not be rewritten: {exc}") from exc
        if written is None:
            raise FitError(f"{original.name} could not be rewritten.")
        check(original, draft, device)
        draft.replace(output)
    finally:
        draft.unlink(missing_ok=True)


def check(original: Path, converted: Path, device: Device) -> None:
    """Raise FitError unless ``converted`` is ``original`` with only the device swapped.

    Two things are verified. The file id has to name exactly the manufacturer,
    product and unit id that were asked for, because FitEditor silently leaves
    files from manufacturers it does not know as they are, and such a file
    would upload fine but count for nothing. And the records, laps and session
    have to be equal to the original's, message for message, since they are
    the ride.

    The messages that say who recorded the ride are expected to differ and
    are not compared.
    """
    before, after = _decode(original), _decode(converted)

    file_id = (after.get("file_id_mesgs") or [{}])[0]
    identity = (file_id.get("manufacturer"), file_id.get("product"), file_id.get("serial_number"))
    if identity != ("garmin", device.product, device.unit_id):
        # FitEditor leaves files from manufacturers it does not know alone.
        raise FitError(
            f"{original.name} still identifies as {identity[0]} product {identity[1]} after the rewrite; "
            "is it really a Karoo file?"
        )
    for kind in RIDE_DATA:
        if before.get(kind) != after.get(kind):
            raise FitError(f"{original.name}: the rewrite changed the ride data ({kind}).")


def _decode(path: Path) -> dict:
    """Decode a FIT file into the Garmin SDK's dictionary of message lists.

    Garmin's own decoder reads the file, on purpose a different library than
    the one that wrote it: a copy only counts as good when the format's owner
    can read it back. The integrity check and the read each get a fresh
    stream, so neither depends on where the other left it.

    A file that fails the integrity check, or decodes with errors, raises
    ``FitError``.
    """
    if not Decoder(Stream.from_file(str(path))).check_integrity():
        raise FitError(f"{path.name} is not an intact FIT file.")
    messages, errors = Decoder(Stream.from_file(str(path))).read(merge_heart_rates=False)
    if errors:
        raise FitError(f"{path.name} cannot be decoded: {errors[0]}")
    return messages
