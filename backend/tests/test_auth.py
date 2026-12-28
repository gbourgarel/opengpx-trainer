import pytest
from fastapi.testclient import TestClient

from opengpx_trainer.app import create_app
from opengpx_trainer.auth import COOKIE, Accounts, AuthError
from opengpx_trainer.profile import Profile
from opengpx_trainer.storage import Storage

PASSWORD = "correct horse"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENGPX_TRAINER_ACCOUNTS", "1")
    app = create_app(Storage(tmp_path))
    with TestClient(app):
        yield app


def register(app, name: str) -> TestClient:
    c = TestClient(app)
    token = app.state.accounts.create_invite()
    r = c.post("/api/auth/register", json={"token": token, "name": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return c


def signed_in(c: TestClient) -> str | None:
    user = c.get("/api/config").json()["user"]
    return user and user["name"]


def test_first_account_is_the_owner_and_accounts_force_the_browser_engine(app):
    a, b = register(app, "alice"), register(app, "bob")
    assert a.get("/api/config").json()["user"]["is_owner"]
    assert not b.get("/api/config").json()["user"]["is_owner"]
    assert a.get("/api/config").json()["engine"] == "browser"


def test_login_logout(app):
    register(app, "alice")
    c = TestClient(app)
    assert signed_in(c) is None
    for name, password in (("alice", "wrong password"), ("nobody", PASSWORD)):
        r = c.post("/api/auth/login", json={"name": name, "password": password})
        assert r.status_code == 401
    r = c.post("/api/auth/login", json={"name": "Alice", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert signed_in(c) == "alice"
    token = c.cookies[COOKIE]
    c.post("/api/auth/logout")
    assert signed_in(c) is None
    c.cookies.set(COOKIE, token)  # the old token is dead on the server too
    assert signed_in(c) is None


def test_https_gets_a_secure_cookie(app):
    register(app, "alice")
    c = TestClient(app, base_url="https://testserver")
    r = c.post("/api/auth/login", json={"name": "alice", "password": PASSWORD})
    assert "secure" in r.headers["set-cookie"].lower()


def test_an_invitation_serves_once_and_expires(app):
    accounts = app.state.accounts
    token = accounts.create_invite()
    accounts.accept_invite(token, "alice", PASSWORD)
    with pytest.raises(AuthError):
        accounts.accept_invite(token, "bob", PASSWORD)
    with pytest.raises(AuthError):
        accounts.accept_invite(accounts.create_invite(ttl_s=-1), "bob", PASSWORD)
    token = accounts.create_invite()
    for name, password in (("ALICE", PASSWORD), ("b o b", PASSWORD), ("bob", "short")):
        with pytest.raises(AuthError):
            accounts.accept_invite(token, name, password)
    assert accounts.accept_invite(token, "bob", PASSWORD).name == "bob"


def test_a_reset_link_changes_the_password_and_ends_the_sessions(app):
    c = register(app, "alice")
    accounts = app.state.accounts
    token = accounts.create_invite(accounts.find("alice").id)
    assert c.post("/api/auth/invite", json={"token": token}).json() == {"reset_name": "alice"}
    TestClient(app).post(
        "/api/auth/register", json={"token": token, "password": "another password"}
    ).raise_for_status()
    assert signed_in(c) is None
    assert accounts.login("alice", "another password")
    with pytest.raises(AuthError):
        accounts.login("alice", PASSWORD)


def test_without_accounts_there_is_no_sign_in(tmp_path):
    with TestClient(create_app(Storage(tmp_path))) as c:
        config = c.get("/api/config").json()
        assert config["accounts"] is False and config["user"] is None
        assert c.post("/api/auth/login", json={}).status_code in (404, 405)
        assert not (tmp_path / "secret.key").exists()


def test_enabling_accounts_encrypts_the_key_already_stored(tmp_path):
    """KNOWN_ISSUES #55: it stayed in clear until the profile was saved again."""
    storage = Storage(tmp_path)
    storage.save_profile(Profile(ftp_w=300, intervals_api_key="s3cret"))
    for _ in range(2):  # again at each start: left as it is
        Accounts(storage)
        assert "s3cret" not in storage._query_one("SELECT value FROM settings")["value"]
        p = storage.load_profile()
        assert (p.ftp_w, p.intervals_api_key) == (300, "s3cret")
