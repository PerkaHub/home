from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http import HTTPStatus
from threading import Lock
from time import monotonic
from typing import Annotated, Any, cast
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError

from ..database import Queries, StorageUnavailable, Transaction
from ..modules.access.authorization import Actor, Role
from ..modules.access.storage import ISSUE_REFRESH
from ..report_cache import ReportCache
from .failures import APIError, forbidden, unauthorized

ACCESS_TTL = 15 * 60
REFRESH_TTL = 7 * 24 * 60 * 60
AUTH_SCHEME = HTTPBearer(auto_error=False)
PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash("dummy-account-never-accepted")


def check_password(encoded: str, password: str) -> bool:
    try:
        return PASSWORDS.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def fingerprint(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


class LoginLimit:
    def __init__(self) -> None:
        self.entries: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self.lock = Lock()

    def check(self, source: str) -> None:
        now = monotonic()
        with self.lock:
            while self.entries and next(iter(self.entries.values()))[0] <= now:
                self.entries.popitem(last=False)
            if source not in self.entries and len(self.entries) >= 4096:
                raise APIError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "rate_limit",
                    "Повторите вход позднее.",
                    retry_after=60,
                )
            expires, count = self.entries.get(source, (now + 60, 0))
            if count >= 10:
                raise APIError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "rate_limit",
                    "Повторите вход позднее.",
                    retry_after=max(1, int(expires - now) + 1),
                )
            self.entries[source] = expires, count + 1


LOGIN_BUCKET = """
local t = tonumber(redis.call('TIME')[1])
local pair = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local capacity = tonumber(ARGV[1])
local interval = 60 / capacity
local elapsed = math.max(0, t - (tonumber(pair[2]) or t))
local tokens = math.min(capacity, (tonumber(pair[1]) or capacity) + elapsed / interval)
local retry = 0
if tokens < 1 then
    retry = math.ceil((1 - tokens) * interval)
else
    tokens = tokens - 1
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'at', t)
redis.call('EXPIRE', KEYS[1], 120)
return retry
"""


class SharedLoginLimit(LoginLimit):
    def __init__(self, cache: ReportCache, scope: str = "login", limit: int = 10) -> None:
        self.redis = cache.client
        self.scope = scope
        self.limit = limit

    def check(self, source: str) -> None:
        try:
            retry = self.redis.eval(
                LOGIN_BUCKET, 1, self.scope + ":" + fingerprint(source), self.limit
            )
        except RedisError as error:
            raise StorageUnavailable("Проверка частоты запросов временно недоступна.") from error
        if isinstance(retry, int) and retry > 0:
            raise APIError(
                HTTPStatus.TOO_MANY_REQUESTS,
                "rate_limit",
                "Повторите запрос позднее.",
                retry_after=retry,
                limit=self.limit,
            )


class Tokens:
    def __init__(self, secret: str) -> None:
        self.secret = secret

    def issue(self, queries: Queries, user: dict[str, Any]) -> dict[str, str | int]:
        now = datetime.now(UTC)
        refresh_expiry = now + timedelta(seconds=REFRESH_TTL)
        session = uuid4()
        queries.execute(ISSUE_REFRESH, session, user["id"], refresh_expiry)
        claims = {
            "sub": str(user["id"]),
            "sid": str(session),
            "iss": "domprozrachno",
            "aud": "domprozrachno-api",
            "iat": now,
        }
        access = jwt.encode(
            {
                **claims,
                "typ": "access",
                "exp": now + timedelta(seconds=ACCESS_TTL),
                "role": user["role"],
                "org": str(user["organization_id"]) if user["organization_id"] else None,
            },
            self.secret,
            algorithm="HS256",
        )
        refresh = jwt.encode(
            {
                **claims,
                "typ": "refresh",
                "exp": refresh_expiry,
            },
            self.secret,
            algorithm="HS256",
        )
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "bearer",
            "expires_in": ACCESS_TTL,
        }

    def decode(self, token: str, kind: str) -> dict[str, Any]:
        try:
            value = jwt.decode(
                token,
                self.secret,
                algorithms=["HS256"],
                issuer="domprozrachno",
                audience="domprozrachno-api",
                options={"require": ["sub", "sid", "iss", "aud", "iat", "exp", "typ"]},
            )
            if value["typ"] != kind:
                raise ValueError("Неверный вид маркера.")
            value["sub"] = UUID(value["sub"])
            value["sid"] = UUID(value["sid"])
            return value
        except (jwt.InvalidTokenError, TypeError, ValueError) as error:
            raise unauthorized() from error

    def actor(self, access_token: str) -> Actor:
        claims = self.decode(access_token, "access")
        role = claims.get("role")
        try:
            if role not in ("representative", "accountant", "resident") or "org" not in claims:
                raise ValueError("Неверные полномочия.")
            organization = UUID(claims["org"]) if claims["org"] is not None else None
            if (role == "resident") != (organization is None):
                raise ValueError("Неверная организация.")
            return Actor(claims["sub"], cast(Role, role), organization, claims["sid"])
        except (TypeError, ValueError) as error:
            raise unauthorized() from error


def token_service(request: Request) -> Tokens:
    return cast(Tokens, request.app.state.tokens)


def current_actor(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(AUTH_SCHEME)],
) -> Actor:
    if not credentials:
        raise unauthorized()
    actor = token_service(request).actor(credentials.credentials)
    cache = request.app.state.report_cache
    if (
        cache is not None
        and request.method == "POST"
        and request.url.path.endswith("/publications")
    ):
        SharedLoginLimit(cache, "publish", 30).check(str(actor.user_id))
    return actor


def transaction(request: Request) -> Transaction:
    return cast(Transaction, request.app.state.transaction)


def require_role(actor: Actor, *roles: Role) -> None:
    if actor.role not in roles:
        raise forbidden()


CurrentActor = Annotated[Actor, Depends(current_actor)]
TransactionScope = Annotated[Transaction, Depends(transaction)]
