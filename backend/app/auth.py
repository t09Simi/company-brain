from hashlib import sha256
from hmac import digest as hmac_digest
from secrets import compare_digest, token_urlsafe
from typing import Annotated

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from psycopg import sql
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, ValidationError

from app.db import connect_database

router = APIRouter()
SESSION_COOKIE = "session"
CSRF_HEADER = "X-CSRF-Token"
VALID_SESSION = sql.SQL("""
    s.token_digest = %s
    AND s.revoked_at IS NULL
    AND s.expires_at > statement_timestamp()
    AND s.last_seen_at > statement_timestamp() - INTERVAL '15 minutes'
    AND u.is_active
""")
password_hasher = PasswordHasher()
# Perform a comparable verification when the email has no matching user.
dummy_password_hash = password_hasher.hash(token_urlsafe(32))


class LoginCredentials(BaseModel):
    email: Annotated[str, Field(min_length=1, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=1024)]


class CurrentUser(BaseModel):
    id: int
    email: str
    display_name: str
    role: str


def create_session(email: str, password: str) -> str | None:
    with connect_database() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT id, password_hash FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        password_hash = user["password_hash"] if user else dummy_password_hash
        try:
            password_matches = password_hasher.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return None
        if user is None or not password_matches:
            return None

        token = token_urlsafe(32)
        # Check the account at issuance, after password verification has finished.
        cursor.execute(
            """
            INSERT INTO sessions (token_digest, user_id)
            SELECT %s, id FROM users
            WHERE id = %s AND is_active AND password_hash = %s
            FOR UPDATE
            """,
            (sha256(token.encode()).digest(), user["id"], password_hash),
        )
        if cursor.rowcount == 0:
            return None
    return token


def find_current_user(cursor, token_digest: bytes) -> CurrentUser | None:
    cursor.execute(
        sql.SQL(
            """
            SELECT u.id, u.email, u.display_name, u.role
            FROM sessions AS s
            JOIN users AS u ON u.id = s.user_id
            WHERE {valid_session}
            """).format(valid_session=VALID_SESSION),
        (token_digest,),
    )
    user = cursor.fetchone()
    return CurrentUser.model_validate(user) if user else None

def resolve_session(token: str) -> CurrentUser | None:
    with connect_database() as connection, connection.cursor(row_factory=dict_row) as cursor:
        return find_current_user(cursor, sha256(token.encode()).digest())

def record_activity(token: str) -> bool:
    token_digest = sha256(token.encode()).digest()
    with connect_database() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            sql.SQL("""
                UPDATE sessions AS s SET last_seen_at = statement_timestamp()
                FROM users AS u
                WHERE u.id = s.user_id AND {valid_session}
                  AND s.last_seen_at <= statement_timestamp() - INTERVAL '1 minute'
                """).format(valid_session=VALID_SESSION),
            (token_digest,),
        )
        if cursor.rowcount:
            return True
        # A recent refresh and an invalid session both skip the write.
        return find_current_user(cursor, token_digest) is not None

def revoke_session(token: str) -> bool:
    with connect_database() as connection:
        result = connection.execute(
            sql.SQL("""
                UPDATE sessions AS s SET revoked_at = statement_timestamp()
                FROM users AS u
                WHERE u.id = s.user_id AND {valid_session}
                """).format(valid_session=VALID_SESSION),
            (sha256(token.encode()).digest(),),
        )
        return result.rowcount == 1


def csrf_token(session: str) -> str:
    # Use the random per-session secret as the key, with a separate purpose string.
    return hmac_digest(session.encode(), b"company-brain:csrf", "sha256").hex()

def require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    expected_origin = f"{request.url.scheme}://{request.url.netloc}"
    if origin is not None and origin != expected_origin:
        raise HTTPException(403, "Origin not allowed")

def require_session_write(request: Request, session: str | None) -> str:
    require_same_origin(request)
    if not session:
        raise HTTPException(401, "Sign-in required")
    submitted_token = request.headers.get(CSRF_HEADER, "")
    if not compare_digest(submitted_token.encode(), csrf_token(session).encode()):
        raise HTTPException(403, "Invalid CSRF token")
    return session

@router.post("/auth/login", status_code=204)
def login(request: Request, credentials: dict) -> Response:
    require_same_origin(request)
    try:
        login_data = LoginCredentials.model_validate(credentials)
    except ValidationError as exc:
        raise HTTPException(422, "Supply a valid email and password") from exc

    try:
        token = create_session(login_data.email.strip().lower(), login_data.password)
    except (psycopg.OperationalError, KeyError) as exc:
        raise HTTPException(503, "Sign-in temporarily unavailable") from exc
    if token is None:
        raise HTTPException(401, "Invalid email or password")

    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    response.headers[CSRF_HEADER] = csrf_token(token)
    return response

def require_current_user(
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> CurrentUser:
    if not session:
        raise HTTPException(401, "Sign-in required")
    try:
        user = resolve_session(session)
    except (psycopg.OperationalError, KeyError) as exc:
        raise HTTPException(503, "Session check temporarily unavailable") from exc
    if user is None:
        raise HTTPException(401, "Sign-in required")
    return user

@router.get("/me")
def me(
    response: Response,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> CurrentUser:
    if not session:
        raise HTTPException(401, "Sign-in required")
    try:
        user = require_current_user(session)
    except (psycopg.OperationalError, KeyError) as exc:
        raise HTTPException(503, "Session check temporarily unavailable") from exc
    if user is None:
        raise HTTPException(401, "Sign-in required")

    response.headers["Cache-Control"] = "no-store"
    response.headers[CSRF_HEADER] = csrf_token(session)
    return user

@router.post("/auth/activity", status_code=204)
def activity(
    request: Request,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> Response:
    token = require_session_write(request, session)
    try:
        active = record_activity(token)
    except (psycopg.OperationalError, KeyError) as exc:
        raise HTTPException(503, "Session update temporarily unavailable") from exc
    if not active:
        raise HTTPException(401, "Sign-in required")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/auth/logout", status_code=204)
def logout(
    request: Request,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> Response:
    token = require_session_write(request, session)
    try:
        revoked = revoke_session(token)
    except (psycopg.OperationalError, KeyError) as exc:
        raise HTTPException(503, "Sign-out temporarily unavailable") from exc
    if not revoked:
        raise HTTPException(401, "Sign-in required")

    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    return response

