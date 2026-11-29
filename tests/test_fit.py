import pytest
from fit_file_faker.vendor.fit_tool.profile.profile_type import Manufacturer
from helpers import EDGE, KAROO_SERIAL, karoo_fit

from karoo_to_garmin import fit
from karoo_to_garmin.errors import FitError
from karoo_to_garmin.fit import Device, convert


@pytest.fixture
def original(tmp_path):
    path = tmp_path / "ride.fit"
    path.write_bytes(karoo_fit())
    return path


def test_convert_names_the_garmin_device_everywhere_the_karoo_was(original, tmp_path):
    out = tmp_path / "garmin.fit"
    convert(original, out, EDGE)
    messages = fit._decode(out)

    [file_id] = messages["file_id_mesgs"]
    assert (file_id["manufacturer"], file_id["product"], file_id["serial_number"]) == ("garmin", 4440, EDGE.unit_id)
    [creator] = messages["device_info_mesgs"]
    assert (creator["manufacturer"], creator["product"], creator["serial_number"]) == ("garmin", 4440, EDGE.unit_id)
    assert messages["file_creator_mesgs"] == [{"software_version": 3133}]
    assert KAROO_SERIAL not in {file_id["serial_number"], creator["serial_number"]}


def test_convert_leaves_the_ride_itself_untouched(original, tmp_path):
    out = tmp_path / "garmin.fit"
    convert(original, out, EDGE)
    before, after = fit._decode(original), fit._decode(out)
    assert len(after["record_mesgs"]) == 30
    for kind in fit.RIDE_DATA:
        assert after[kind] == before[kind]


def test_convert_without_firmware_writes_no_file_creator(original, tmp_path):
    out = tmp_path / "garmin.fit"
    convert(original, out, Device(product=4440, unit_id=EDGE.unit_id))
    assert "file_creator_mesgs" not in fit._decode(out)


def test_convert_rejects_bytes_that_are_no_fit_file(tmp_path):
    broken = tmp_path / "broken.fit"
    broken.write_bytes(b"this is not a fit file at all")
    out = tmp_path / "garmin.fit"
    with pytest.raises(FitError, match="broken.fit is not a readable FIT file"):
        convert(broken, out, EDGE)
    assert not out.exists()


def test_convert_refuses_a_file_that_keeps_its_old_identity(tmp_path):
    # FitEditor only rewrites manufacturers it knows; a Stages file passes through as it is.
    stages = tmp_path / "stages.fit"
    stages.write_bytes(karoo_fit(manufacturer=Manufacturer.STAGES_CYCLING.value))
    out = tmp_path / "garmin.fit"
    with pytest.raises(FitError, match="still identifies as stages_cycling product 3"):
        convert(stages, out, EDGE)
    # Nothing half-done is left where the uploader would find it.
    assert list(tmp_path.iterdir()) == [stages]


def test_convert_reports_a_file_the_editor_chokes_on(original, tmp_path, monkeypatch):
    def explode(self, source, output):
        raise RuntimeError("field too long")

    monkeypatch.setattr(fit.FitEditor, "edit_fit", explode)
    with pytest.raises(FitError, match="could not be rewritten: field too long"):
        convert(original, tmp_path / "garmin.fit", EDGE)


def test_convert_reports_an_editor_that_gives_up(original, tmp_path, monkeypatch):
    monkeypatch.setattr(fit.FitEditor, "edit_fit", lambda self, source, output: None)
    with pytest.raises(FitError, match="could not be rewritten"):
        convert(original, tmp_path / "garmin.fit", EDGE)


def test_check_notices_changed_ride_data(original, tmp_path):
    out = tmp_path / "garmin.fit"
    convert(original, out, EDGE)
    longer = tmp_path / "longer.fit"
    longer.write_bytes(karoo_fit(seconds=31))
    with pytest.raises(FitError, match=r"changed the ride data \(record_mesgs\)"):
        fit.check(longer, out, EDGE)


def test_check_rejects_a_truncated_file(original, tmp_path):
    out = tmp_path / "garmin.fit"
    convert(original, out, EDGE)
    out.write_bytes(out.read_bytes()[:-40])
    with pytest.raises(FitError, match="not an intact FIT file"):
        fit.check(original, out, EDGE)


def test_check_reports_decoder_errors(original, monkeypatch):
    monkeypatch.setattr(fit.Decoder, "read", lambda self, **kw: ({}, ["bad record at 12"]))
    with pytest.raises(FitError, match="cannot be decoded: bad record at 12"):
        fit.check(original, original, EDGE)


@pytest.mark.parametrize(
    ("product", "name"),
    [(4440, "Edge 1050"), (3122, "Edge 830"), (999999, "product 999999")],
)
def test_device_name(product, name):
    assert Device(product=product, unit_id=1).name == name
