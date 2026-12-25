from pathlib import Path

import pytest

from opengpx_trainer.importer import import_data
from opengpx_trainer.profile import Profile
from opengpx_trainer.storage import Storage


def local_install(folder: Path, fit_path: str = "C:\\Users\\c\\rides\\a.fit") -> Path:
    s = Storage(folder)
    route = s.add_route("Col", "<gpx/>", {"distance_m": 1000})
    workout = s.add_workout({"name": "SST", "steps": []})
    (s.rides_dir / "a.fit").write_bytes(b"fit")
    s.add_ride(
        "2026-11-01T10:00:00+00:00",
        "gpx",
        "Col",
        {"duration_s": 60},
        fit_path,
        start={"route_id": route, "workout_id": workout},
    )
    s.save_profile(Profile.from_dict({"ftp_w": 260, "intervals_api_key": "s3cret"}, strict=False))
    s.close()
    return folder


@pytest.fixture
def server(tmp_path):
    return Storage(tmp_path / "server")


def test_import_brings_everything_to_one_user(tmp_path, server):
    # the ids of the account differ from those of the local install
    server.add_route("Other", "<gpx>o</gpx>", {})
    server.add_workout({"name": "Other"})
    user = server.for_user(2)
    user.add_ride("2026-12-20T10:00:00.000Z", "erg", "Online", {}, "")

    done = import_data(user, local_install(tmp_path / "theirs"))

    assert (done.rides, done.routes, done.workouts, done.profile) == (1, 1, 1, True)
    newest, oldest = user.list_rides()
    assert (newest["name"], oldest["name"]) == ("Online", "Col")  # by date, not import order
    assert Path(oldest["fit_path"]) == user.rides_dir / "a.fit"
    assert Path(oldest["fit_path"]).read_bytes() == b"fit"
    again = user.ride_again()[0]
    assert (again["route_name"], again["workout_name"]) == ("Col", "SST")
    profile = user.load_profile()
    assert profile.ftp_w == 260 and profile.intervals_api_key == ""
    assert server.list_rides() == []  # nothing for the others


def test_import_twice_adds_nothing(tmp_path, server):
    theirs = local_install(tmp_path / "theirs")
    import_data(server.for_user(2), theirs)
    done = import_data(server.for_user(2), theirs)
    assert (done.rides, done.routes, done.workouts, done.skipped) == (0, 0, 0, 3)
    assert len(server.for_user(2).list_rides()) == 1


def test_profile_filled_online_is_kept(tmp_path, server):
    theirs = local_install(tmp_path / "theirs")
    user = server.for_user(2)
    user.save_profile(Profile.from_dict({"ftp_w": 200, "intervals_api_key": "mine"}, strict=False))
    assert not import_data(user, theirs).profile
    assert user.load_profile().ftp_w == 200
    assert import_data(user, theirs, replace_profile=True).profile
    assert (user.load_profile().ftp_w, user.load_profile().intervals_api_key) == (260, "mine")


def test_no_file_outside_the_folder_is_read(tmp_path, server):
    secret = tmp_path / "secret.fit"
    secret.write_bytes(b"not theirs")
    theirs = local_install(tmp_path / "theirs", str(secret))
    (theirs / "rides" / "a.fit").unlink()
    (theirs / "rides" / "secret.fit").symlink_to(secret)
    done = import_data(server.for_user(2), theirs)
    assert done.without_fit == 1 and server.for_user(2).list_rides()[0]["fit_path"] is None


def test_a_failure_leaves_the_account_as_it_was(tmp_path, server):
    theirs = local_install(tmp_path / "theirs")
    s = Storage(theirs)
    s.add_ride("2026-11-02T10:00:00", "erg", "Broken", {}, "")
    s._exec("UPDATE rides SET start='{' WHERE name='Broken'")
    s.close()
    user = server.for_user(2)
    with pytest.raises(ValueError, match="Cannot read"):
        import_data(user, theirs)
    assert user.list_rides() == user.list_routes() == []
    assert list(user.rides_dir.iterdir()) == []


def test_a_folder_without_database_is_refused(tmp_path, server):
    with pytest.raises(ValueError, match="No opengpx-trainer.db"):
        import_data(server, tmp_path)
