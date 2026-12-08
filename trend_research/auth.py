"""Single-admin, server-side sessions. Browser never handles provider or management tokens."""
import hashlib
import hmac
import secrets
import time
from collections import deque
from threading import Lock

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select

from .storage import auth_sessions

COOKIE = "trend_session"
CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "TrendObservatory"
router = APIRouter(prefix="/v1/auth", tags=["authentication"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=1024)


class LoginLimiter:
    """Bound password attempts for the single-admin deployment, without trusting proxy headers."""
    def __init__(self):
        self.attempts = deque()
        self.lock = Lock()

    def take(self):
        now = time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 10:
                raise HTTPException(429, "Too many login attempts. Try again in a minute.",
                                    headers={"Retry-After": "60"})
            self.attempts.append(now)


def digest(settings, token):
    # Rotating either configured credential invalidates previously issued sessions.
    return hmac.new(settings.auth_password.encode(),
                    (settings.auth_user + "\0" + token).encode(), hashlib.sha256).hexdigest()


def authenticated(store, token):
    if not token or len(token) > 128 or not store.settings.auth_password:
        return False
    with store.engine.connect() as c:
        return c.execute(select(auth_sessions.c.digest).where(
            auth_sessions.c.digest == digest(store.settings, token),
            auth_sessions.c.expires_at > int(time.time())
        )).scalar_one_or_none() is not None


def revoke(store, token):
    if token and len(token) <= 128:
        with store.engine.begin() as c:
            c.execute(delete(auth_sessions).where(auth_sessions.c.digest == digest(store.settings, token)))


def csrf(request):
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(403, "Missing same-origin request header")
    # No CORS is enabled. Explicitly reject cross-site browser fetches as defense in depth.
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site request denied")


@router.post("/login")
def login(credentials: Credentials, request: Request, response: Response):
    store = request.app.state.store
    settings = store.settings
    csrf(request)
    if not settings.auth_password:
        raise HTTPException(503, "Configure WEB_AUTH_PASSWORD")
    request.app.state.login_limiter.take()
    user_ok = hmac.compare_digest(credentials.username.encode(), settings.auth_user.encode())
    password_ok = hmac.compare_digest(credentials.password.encode(), settings.auth_password.encode())
    if not (user_ok and password_ok):
        raise HTTPException(401, "Invalid username or password")
    revoke(store, request.cookies.get(COOKIE))
    token = secrets.token_urlsafe(32)
    ttl = settings.session_hours * 3600
    now = int(time.time())
    with store.engine.begin() as c:
        c.execute(delete(auth_sessions).where(auth_sessions.c.expires_at <= now))
        c.execute(insert(auth_sessions).values(digest=digest(settings, token), expires_at=now+ttl))
    response.set_cookie(COOKIE, token, max_age=ttl, httponly=True, secure=settings.cookie_secure,
                        samesite="strict", path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"username":settings.auth_user}


@router.get("/session")
def session(request: Request, response: Response):
    store = request.app.state.store
    response.headers["Cache-Control"] = "no-store"
    if not authenticated(store, request.cookies.get(COOKIE)):
        raise HTTPException(401, "Sign in required")
    return {"username":store.settings.auth_user}


@router.post("/logout")
def logout(request: Request, response: Response):
    csrf(request)
    store = request.app.state.store
    revoke(store, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=store.settings.cookie_secure,
                           samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"signed_out":True}
