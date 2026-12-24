import numpy as np
import pytest
from fastapi.testclient import TestClient

from opengpx_trainer import limits
from opengpx_trainer.gpx.route import Route

from .test_auth import PASSWORD, app, register  # noqa: F401 (fixture)


def test_failed_logins_are_counted_over_a_window():
    f = limits.FailedLogins()
    for _ in range(limits.MAX_PER_NAME_AND_ADDRESS):
        assert f.allowed("Alice", "1.2.3.4", now=0)
        f.failed("alice", "1.2.3.4", now=0)
    assert not f.allowed("ALICE", "1.2.3.4", now=1)
    assert f.allowed("alice", "5.6.7.8", now=1)  # not locked out by someone else
    assert f.allowed("bob", "1.2.3.4", now=1)
    assert f.allowed("alice", "1.2.3.4", now=limits.WINDOW_S + 1)


def test_an_address_trying_many_names_is_stopped():
    f = limits.FailedLogins()
    for i in range(limits.MAX_PER_ADDRESS):
        f.failed(f"user{i}", "1.2.3.4", now=0)
    assert not f.allowed("other", "1.2.3.4", now=1)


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
