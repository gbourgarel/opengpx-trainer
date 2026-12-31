import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from opengpx_trainer import limits
from opengpx_trainer.auth import AuthError
from opengpx_trainer.gpx.route import Route
from opengpx_trainer.workouts.parsers import parse_zwo

from .test_auth import PASSWORD, app, register  # noqa: F401 (fixture)


def test_failed_logins_are_counted_over_a_window():
    f = limits.FailedLogins()
    for _ in range(limits.MAX_PER_NAME_AND_ADDRESS):
        assert f.attempt("Alice", "1.2.3.4", now=0)
    assert not f.attempt("ALICE", "1.2.3.4", now=1)
    assert f.attempt("alice", "5.6.7.8", now=1)  # not locked out by someone else
    assert f.attempt("bob", "1.2.3.4", now=1)
    assert f.attempt("alice", "1.2.3.4", now=limits.WINDOW_S + 1)


def test_right_passwords_do_not_count():
    f = limits.FailedLogins()
    for _ in range(3 * limits.MAX_PER_ADDRESS):
        assert f.attempt("alice", "1.2.3.4", now=0)
        f.succeeded("alice", "1.2.3.4")


def test_an_address_trying_many_names_is_stopped():
    f = limits.FailedLogins()
    for i in range(limits.MAX_PER_ADDRESS):
        assert f.attempt(f"user{i}", "1.2.3.4", now=0)
    assert not f.attempt("other", "1.2.3.4", now=1)


def test_login_answers_429_after_too_many_failures(app):  # noqa: F811
    register(app, "alice")
    c = TestClient(app)
    for _ in range(limits.MAX_PER_NAME_AND_ADDRESS):
        r = c.post("/api/auth/login", json={"name": "alice", "password": "wrong"})
        assert r.status_code == 401
    r = c.post("/api/auth/login", json={"name": "alice", "password": PASSWORD})
    assert r.status_code == 429


def test_large_or_unsized_bodies_are_refused(app):  # noqa: F811
    c = register(app, "alice")
    big = "x" * (limits.body_limit("/api/workouts/import") + 1)
    assert c.post("/api/workouts/import", files={"file": ("a.zwo", big)}).status_code == 413
    anonymous = TestClient(app)
    assert anonymous.post("/api/auth/login", content=b" " * 100_000).status_code == 413
    chunks = iter([b"{}"])
    assert anonymous.post("/api/auth/login", content=chunks).status_code == 411
    headers = c.get("/api/profile").headers
    assert headers["x-frame-options"] == "DENY" and headers["cache-control"] == "no-store"


def test_an_absurdly_long_route_is_refused():
    lat = np.array([0.0, 40.0])
    with pytest.raises(ValueError, match="longer than"):
        Route("x", lat, np.zeros(2), np.zeros(2))


def test_deleting_an_account_cannot_be_used_to_guess_the_password(app):  # noqa: F811
    c = register(app, "alice")
    codes = [
        c.post("/api/account/delete", json={"password": "wrong"}).status_code
        for _ in range(limits.MAX_PER_NAME_AND_ADDRESS + 1)
    ]
    assert codes[-2:] == [403, 429]


def test_a_used_reset_link_ends_the_other_ones(app):  # noqa: F811
    register(app, "alice")
    accounts = app.state.accounts
    uid = accounts.find("alice").id
    first, second = accounts.create_invite(uid), accounts.create_invite(uid)
    accounts.accept_invite(first, "", "another password")
    with pytest.raises(AuthError):
        accounts.invite(second)


@pytest.mark.skipif(os.name == "nt", reason="Windows has ACLs, not these permission bits")
def test_the_data_directory_is_private(app):  # noqa: F811
    assert app.state.st.storage.data_dir.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "body",
    [
        "<IntervalsT Repeat='100000000' OnDuration='1' OffDuration='1'/>",
        "<IntervalsT Repeat='600' OnDuration='1' OffDuration='1'/>" * 2,
        "<SteadyState Duration='inf' Power='1'/>",
        "<SteadyState Duration='nan' Power='1'/>",
        "<SteadyState Duration='60' Power='inf'/>",
    ],
)
def test_oversized_workouts_are_refused(body):
    with pytest.raises(ValueError):
        parse_zwo(f"<workout_file><workout>{body}</workout></workout_file>")
