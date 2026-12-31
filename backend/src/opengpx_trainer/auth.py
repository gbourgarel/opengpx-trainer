"""Accounts of the hosted version (``--accounts``): invitation links, passwords, sessions.

No e-mail: the administrator makes an invitation link (``opengpx-trainer invite``), or a
password reset link (``reset-password``), and hands it over. Passwords are hashed with scrypt;
the browser holds a random session token in a cookie, the database only its SHA-256, so that
logging out (or a reset) ends it on the server.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .limits import FailedLogins
from .storage import Storage, _now

COOKIE = "session"
SESSION_S = 90 * 24 * 3600  # since the last use
INVITE_S = 7 * 24 * 3600
PASSWORD_MIN, PASSWORD_MAX = 10, 200
NAME = re.compile(r"[\w.\-]{2,32}")
# scrypt: 16 MiB and some 50 ms per password
_N, _R, _P = 2**14, 8, 1
_hashing = threading.BoundedSemaphore(4)  # bounds the memory a burst of logins can take


class AuthError(ValueError):
    pass


class TooManyAttempts(AuthError):
    pass


def client_address(request: Request) -> str:
    # behind a local proxy (Tailscale), uvicorn gives the address it forwards
    return request.client.host if request.client else ""


def _scrypt(password: str, salt: bytes) -> bytes:
    with _hashing:
        return hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return ".".join(base64.b64encode(b).decode() for b in (salt, _scrypt(password, salt)))


def check_password(password: str, stored: str) -> bool:
    salt, key = (base64.b64decode(part) for part in stored.split("."))
    return hmac.compare_digest(_scrypt(password, salt), key)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class User:
    id: int
    name: str
    is_owner: bool

    @property
    def scope(self) -> int | None:
        """The owner's data is the local app's (no ``user_id``), see ``Storage.for_user``."""
        return None if self.is_owner else self.id


class Accounts:
    def __init__(self, storage: Storage):
        self.storage = storage
        os.chmod(storage.data_dir, 0o700)  # health data: not for the machine's other users
        storage.secrets.create()
        storage.encrypt_api_keys()  # those saved before there was a key
        self.failures = FailedLogins()
        # compared against for an unknown name: the answer takes as long
        self._nobody = hash_password(secrets.token_urlsafe())

    def _user(self, row) -> User:
        return User(row["id"], row["name"], bool(row["is_owner"]))

    def users(self) -> list[User]:
        return [self._user(r) for r in self.storage._query("SELECT * FROM users ORDER BY id")]

    def find(self, name: str) -> User | None:
        r = self.storage._query_one("SELECT * FROM users WHERE name=?", (name,))
        return self._user(r) if r else None

    def remove(self, user_id: int) -> None:
        """The account itself and what signs it in (its data: ``account.delete_user``)."""
        for table, column in (("sessions", "user_id"), ("invites", "user_id"), ("users", "id")):
            self.storage._exec(f"DELETE FROM {table} WHERE {column}=?", (user_id,))

    # -- invitations --------------------------------------------------------------------
    def create_invite(self, user_id: int | None = None, ttl_s: float = INVITE_S) -> str:
        """A token for a new account, or (``user_id``) for a new password."""
        token = secrets.token_urlsafe(32)
        self.storage._exec("DELETE FROM invites WHERE expires_at < ?", (time.time(),))
        self.storage._exec(
            "INSERT INTO invites(token_hash, user_id, expires_at) VALUES(?,?,?)",
            (_digest(token), user_id, time.time() + ttl_s),
        )
        return token

    def invite(self, token: str) -> str | None:
        """Check a link: the name whose password it resets, None for a new account."""
        r = self.storage._query_one(
            "SELECT invites.user_id, users.name FROM invites "
            "LEFT JOIN users ON users.id = invites.user_id "
            "WHERE token_hash=? AND expires_at >= ?",
            (_digest(token), time.time()),
        )
        if r is None or (r["user_id"] is not None and r["name"] is None):
            raise AuthError("This link is not valid any more: ask for a new one")
        return r["name"]

    def accept_invite(self, token: str, name: str, password: str) -> User:
        if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
            raise AuthError(f"The password needs {PASSWORD_MIN} to {PASSWORD_MAX} characters")
        self.invite(token)  # before hashing, which is costly: only for a valid link
        hashed = hash_password(password)  # outside the lock: slow
        with self.storage._lock:  # one use of a link, one owner
            db = self.storage._db
            r = db.execute(
                "SELECT user_id FROM invites WHERE token_hash=? AND expires_at >= ?",
                (_digest(token), time.time()),
            ).fetchone()
            if r is None:
                raise AuthError("This link is not valid any more: ask for a new one")
            uid = r["user_id"]
            if uid is None:
                if not NAME.fullmatch(name):
                    raise AuthError("User name: 2 to 32 letters, digits, dots, dashes")
                if db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                    raise AuthError("This user name is taken")
                first = db.execute("SELECT 1 FROM users").fetchone() is None
                uid = db.execute(
                    "INSERT INTO users(name, password, is_owner, created_at) VALUES(?,?,?,?)",
                    (name, hashed, first, _now()),
                ).lastrowid
            else:
                db.execute("UPDATE users SET password=? WHERE id=?", (hashed, uid))
                db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                db.execute("DELETE FROM invites WHERE user_id=?", (uid,))  # other reset links
            db.execute("DELETE FROM invites WHERE token_hash=?", (_digest(token),))
            row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            db.commit()
        if row is None:
            raise AuthError("This account does not exist any more")
        return self._user(row)

    # -- sessions -----------------------------------------------------------------------
    def login(self, name: str, password: str) -> User:
        r = self.storage._query_one("SELECT * FROM users WHERE name=?", (name,))
        ok = check_password(password, r["password"] if r else self._nobody)
        if not (ok and r):
            raise AuthError("Wrong user name or password")
        return self._user(r)

    def limited_login(self, name: str, password: str, address: str) -> User:
        """``login``, refused (``TooManyAttempts``) after too many failures."""
        if not self.failures.attempt(name, address):
            raise TooManyAttempts("Too many failed attempts: try again in 15 minutes")
        user = self.login(name, password)
        self.failures.succeeded(name, address)
        return user

    def open_session(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        self.storage._exec("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        self.storage._exec(
            "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES(?,?,?)",
            (_digest(token), user.id, time.time() + SESSION_S),
        )
        return token

    def session_user(self, token: str | None) -> User | None:
        if not token:
            return None
        now = time.time()
        r = self.storage._query_one(
            "SELECT users.*, sessions.expires_at FROM sessions "
            "JOIN users ON users.id = sessions.user_id WHERE token_hash=? AND expires_at >= ?",
            (_digest(token), now),
        )
        if r is None:
            return None
        if r["expires_at"] < now + SESSION_S - 24 * 3600:  # used: at most one write a day
            self.storage._exec(
                "UPDATE sessions SET expires_at=? WHERE token_hash=?",
                (now + SESSION_S, _digest(token)),
            )
        return self._user(r)

    def close_session(self, token: str) -> None:
        self.storage._exec("DELETE FROM sessions WHERE token_hash=?", (_digest(token),))


# -- API --------------------------------------------------------------------------------
class TokenBody(BaseModel):
    token: str = Field(max_length=200)


class RegisterBody(TokenBody):
    name: str = Field("", max_length=32)  # ignored by a password reset link
    password: str = Field(max_length=PASSWORD_MAX)


class LoginBody(BaseModel):
    name: str = Field(max_length=32)
    password: str = Field(max_length=PASSWORD_MAX)


def user_info(user: User | None) -> dict | None:
    return None if user is None else {"id": user.id, "name": user.name, "is_owner": user.is_owner}


def router(accounts: Accounts) -> APIRouter:
    # sync endpoints: the password hashing runs in the threadpool
    r = APIRouter(prefix="/api/auth")

    def sign_in(user: User, request: Request, response: Response) -> dict:
        response.set_cookie(
            COOKIE,
            accounts.open_session(user),
            max_age=SESSION_S,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",  # plain http: localhost, private network
        )
        return {"user": user_info(user)}

    @r.post("/invite")
    def invite(body: TokenBody):
        try:
            return {"reset_name": accounts.invite(body.token)}
        except AuthError as e:
            raise HTTPException(404, str(e)) from e

    @r.post("/register")
    def register(body: RegisterBody, request: Request, response: Response):
        try:
            user = accounts.accept_invite(body.token, body.name.strip(), body.password)
        except AuthError as e:
            raise HTTPException(422, str(e)) from e
        return sign_in(user, request, response)

    @r.post("/login")
    def login(body: LoginBody, request: Request, response: Response):
        try:
            user = accounts.limited_login(body.name.strip(), body.password, client_address(request))
        except TooManyAttempts as e:
            raise HTTPException(429, str(e)) from e
        except AuthError as e:
            raise HTTPException(401, str(e)) from e
        return sign_in(user, request, response)

    @r.post("/logout")
    def logout(request: Request, response: Response):
        accounts.close_session(request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE)
        return {"ok": True}

    return r
