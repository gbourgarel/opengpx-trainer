"""Where the data lives: the data directory and its environment variable, FIT paths after the
directory was moved by hand."""

from opengpx_trainer import storage as st
from opengpx_trainer.envvars import env
from opengpx_trainer.storage import Storage


def test_variables_are_read_under_the_app_prefix_only(monkeypatch):
    monkeypatch.setenv("HOMETRAINER_ANT_LOG", "/old.csv")  # the app's former name: ignored
    monkeypatch.delenv("OPENGPX_TRAINER_ANT_LOG", raising=False)
    assert env("ANT_LOG") is None
    monkeypatch.setenv("OPENGPX_TRAINER_ANT_LOG", "/new.csv")
    assert env("ANT_LOG") == "/new.csv"
    monkeypatch.setenv("OPENGPX_TRAINER_ANT_LOG", "")
    assert env("ANT_LOG") is None


def test_data_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENGPX_TRAINER_DATA", raising=False)
    assert st.default_data_dir(tmp_path) == tmp_path / ".opengpx-trainer"
    monkeypatch.setenv("OPENGPX_TRAINER_DATA", str(tmp_path / "custom"))
    assert st.default_data_dir(tmp_path) == tmp_path / "custom"


def test_fit_paths_follow_a_data_directory_moved_by_hand(tmp_path):
    old_dir, new_dir = tmp_path / "old", tmp_path / "new"
    s = Storage(old_dir)
    old_fit = s.rides_dir / "ride.fit"
    old_fit.write_bytes(b"fit")
    rid = s.add_ride(
        started_at="2026-11-01T10:00:00",
        mode="erg",
        name="Old ride",
        summary={},
        fit_path=str(old_fit),
    )
    s.close()
    old_dir.rename(new_dir)

    s = Storage(new_dir)
    ride = s.get_ride(rid)
    assert ride["name"] == "Old ride"
    assert ride["fit_path"] == str(new_dir / "rides" / "ride.fit")
    s.close()
