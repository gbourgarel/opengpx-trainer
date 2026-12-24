import pytest

from opengpx_trainer.backup import backup
from opengpx_trainer.storage import Storage


def test_a_backup_can_be_used_as_a_data_directory(tmp_path):
    s = Storage(tmp_path / "data")
    s.secrets.create()
    s.add_workout({"name": "w"})
    (s.rides_dir / "a.fit").write_bytes(b"fit")
    s.add_ride("2026-12-24T10:00:00", "erg", "ride", {}, str(s.rides_dir / "a.fit"))
    out = backup(s.data_dir, tmp_path / "backups")  # while open, as with the server running
    s.close()
    copy = Storage(out)
    assert [w["name"] for w in copy.list_workouts()] == ["w"]
    assert (copy.rides_dir / "a.fit").read_bytes() == b"fit" and copy.secrets.path.is_file()
    # its rides are its own files, not the originals
    assert copy.list_rides()[0]["fit_path"] == str((out / "rides" / "a.fit").resolve())
    copy.close()


def test_nothing_to_back_up(tmp_path):
    with pytest.raises(ValueError):
        backup(tmp_path, tmp_path / "backups")
