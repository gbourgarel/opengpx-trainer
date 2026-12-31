import pytest

from opengpx_trainer.profile import Profile
from opengpx_trainer.storage import Storage


@pytest.fixture
def storage(tmp_path):
    s = Storage(tmp_path)
    yield s
    s.close()


def add_all(s: Storage) -> tuple[int, int, int]:
    wid = s.add_workout({"name": "w"})
    rid = s.add_route("r", "<gpx/>", {})
    fit = s.rides_dir / "a.fit"
    fit.write_bytes(b"fit")
    ride = s.add_ride("2026-12-24T10:00:00", "erg", "ride", {}, str(fit), "s1", {"workout_id": wid})
    return wid, rid, ride


def test_a_user_sees_and_changes_only_their_rows(storage):
    wid, rid, ride = add_all(storage)  # the owner
    b = storage.for_user(2)
    assert b.list_workouts() == b.list_routes() == b.list_rides() == b.ride_again() == []
    assert b.get_workout(wid) is b.get_route_gpx(rid) is b.get_ride(ride) is None
    assert b.ride_for_session("s1") is None

    b.delete_workout(wid)
    b.delete_route(rid)
    assert not b.delete_ride(ride)
    assert not b.rename_ride(ride, "mine")
    b.set_ride_feedback(ride, 5, None)
    b.set_ride_intervals_id(ride, "x")

    assert storage.get_workout(wid) and storage.get_route_gpx(rid)
    mine = storage.get_ride(ride)
    assert mine["name"] == "ride" and mine["intervals_activity_id"] is None
    assert "rpe" not in mine["summary"]


def test_users_have_their_own_fit_folder_and_profile(storage):
    b = storage.for_user(2)
    assert b.rides_dir == storage.rides_dir / "2"
    storage.save_profile(Profile(ftp_w=300))
    b.save_profile(Profile(ftp_w=150))
    assert storage.load_profile().ftp_w == 300
    assert b.load_profile().ftp_w == 150
    assert storage.for_user(3).load_profile().ftp_w == Profile().ftp_w


def test_api_key_is_encrypted_once_there_is_a_key(storage):
    storage.save_profile(Profile(intervals_api_key="clear"))
    assert "clear" in storage._query_one("SELECT value FROM settings")["value"]

    storage.secrets.create()
    assert storage.load_profile().intervals_api_key == "clear"  # stored before the key
    storage.save_profile(Profile(intervals_api_key="hidden"))
    assert "hidden" not in storage._query_one("SELECT value FROM settings")["value"]
    assert storage.load_profile().intervals_api_key == "hidden"

    storage.secrets.path.unlink()
    assert storage.load_profile().intervals_api_key == ""
