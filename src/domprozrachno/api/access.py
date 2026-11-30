from hashlib import sha256
from http import HTTPStatus
from secrets import token_urlsafe
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from ..database import Row
from ..modules.access.storage import (
    ACCEPT_INVITATION,
    CREATE_ACCOUNT,
    CREATE_HOUSE,
    CREATE_INVITATION,
    INVITATION_ACCOUNT,
    MARK_USED,
    REVOKE_REFRESH,
    ROTATE_REFRESH,
    USER_BY_EMAIL,
    USER_BY_ID,
    AccessRepository,
)
from .failures import APIError, conflict, missing, unauthorized
from .security import (
    DUMMY_HASH,
    CurrentActor,
    LoginLimit,
    TransactionScope,
    check_password,
    require_role,
    token_service,
)

router = APIRouter(prefix="/v1")
type Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
type Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]
type EncodedToken = Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Input):
    email: Text
    password: Password


class Refresh(Input):
    refresh_token: EncodedToken


class HouseInput(Input):
    address: Text


class AccountInput(Input):
    number: Text


class InviteInput(Input):
    code: Text


@router.post("/sessions", status_code=201)
def login(
    body: Login, response: Response, request: Request, tx: TransactionScope
) -> dict[str, str | int]:
    rate_limit = cast(LoginLimit, request.app.state.login_limit)
    rate_limit.check(request.client.host if request.client else "unknown")
    with tx.open() as db:
        user = db.one(USER_BY_EMAIL, body.email.lower())
    matches = check_password(user["password_hash"] if user else DUMMY_HASH, body.password)
    if not user or not matches:
        raise APIError(HTTPStatus.UNAUTHORIZED, "bad_credentials", "Неверный адрес или пароль.")
    with tx.open() as db:
        result = token_service(request).issue(db, user)
    response.headers["Location"] = "/v1/sessions/current"
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/sessions/refreshes", status_code=201)
def refresh(
    body: Refresh, response: Response, request: Request, tx: TransactionScope
) -> dict[str, str | int]:
    tokens = token_service(request)
    claims = tokens.decode(body.refresh_token, "refresh")
    with tx.open() as db:
        if not db.one(ROTATE_REFRESH, claims["sid"], claims["sub"]):
            raise unauthorized()
        user = db.one(USER_BY_ID, claims["sub"])
        if user is None:
            raise unauthorized()
        result = tokens.issue(db, user)
    response.headers["Location"] = "/v1/sessions/current"
    response.headers["Cache-Control"] = "no-store"
    return result


@router.delete("/sessions/current", status_code=204)
def logout(actor: CurrentActor, tx: TransactionScope) -> Response:
    with tx.open() as db:
        db.execute(REVOKE_REFRESH, actor.session_id)
    return Response(status_code=204)


@router.post("/houses", status_code=201)
def create_house(
    body: HouseInput, actor: CurrentActor, tx: TransactionScope, response: Response
) -> Row:
    require_role(actor, "representative")
    house_id = uuid4()
    with tx.open() as db:
        result = db.one(CREATE_HOUSE, house_id, actor.organization_id, body.address)
        assert result is not None
    response.headers["Location"] = f"/v1/houses/{house_id}"
    return result


@router.post("/houses/{house_id}/accounts", status_code=201)
def create_account(
    house_id: UUID,
    body: AccountInput,
    actor: CurrentActor,
    tx: TransactionScope,
    response: Response,
) -> Row:
    require_role(actor, "representative")
    account_id = uuid4()
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_house(house_id):
            raise missing()
        result = db.one(CREATE_ACCOUNT, account_id, house_id, body.number)
        assert result is not None
    response.headers["Location"] = f"/v1/accounts/{account_id}"
    return result


@router.post("/accounts/{account_id}/invitations", status_code=201)
def create_invitation(
    account_id: UUID, actor: CurrentActor, tx: TransactionScope, response: Response
) -> Row:
    require_role(actor, "representative")
    invite_id = uuid4()
    code = token_urlsafe(24)
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_account(account_id):
            raise missing()
        result = db.one(CREATE_INVITATION, invite_id, account_id, sha256(code.encode()).hexdigest())
        assert result is not None
    response.headers["Location"] = f"/v1/accounts/{account_id}/invitations/{invite_id}"
    response.headers["Cache-Control"] = "no-store"
    return {**result, "code": code}


@router.post("/memberships", status_code=201)
def accept_invitation(
    body: InviteInput, actor: CurrentActor, tx: TransactionScope, response: Response
) -> Row:
    require_role(actor, "resident")
    with tx.open() as db:
        invite = db.one(INVITATION_ACCOUNT, sha256(body.code.encode()).hexdigest())
        if not invite:
            raise missing()
        if invite["used_at"]:
            raise conflict("invitation_used", "Приглашение уже принято.")
        if not invite["active"]:
            raise missing()
        if not db.one(ACCEPT_INVITATION, actor.user_id, invite["account_id"], invite["id"]):
            raise conflict("membership_exists", "У жителя или счёта уже есть привязка.")
        db.execute(MARK_USED, invite["id"])
    response.headers["Location"] = "/v1/accounts/current"
    return {"account_id": invite["account_id"], "house_id": invite["house_id"]}


@router.get("/accounts/current")
def current_account(actor: CurrentActor, tx: TransactionScope) -> Row:
    require_role(actor, "resident")
    with tx.open() as db:
        result = AccessRepository(db, actor).current_account()
        if result is None:
            raise missing()
        return result
