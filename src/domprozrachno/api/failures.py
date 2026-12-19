from http import HTTPStatus

from fastapi import Request
from fastapi.responses import JSONResponse

from .problems import problem


class APIError(Exception):
    def __init__(
        self, status: HTTPStatus, code: str, detail: str, *, retry_after: int = 0, limit: int = 10
    ):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.retry_after = retry_after
        self.limit = limit


def missing() -> APIError:
    return APIError(HTTPStatus.NOT_FOUND, "not_found", "Ресурс не найден.")


def unauthorized() -> APIError:
    return APIError(HTTPStatus.UNAUTHORIZED, "unauthorized", "Требуется действующий маркер.")


def forbidden() -> APIError:
    return APIError(HTTPStatus.FORBIDDEN, "forbidden", "Для действия требуется другая роль.")


def conflict(code: str, detail: str) -> APIError:
    return APIError(HTTPStatus.CONFLICT, code, detail)


def invalid(code: str, detail: str) -> APIError:
    return APIError(HTTPStatus.UNPROCESSABLE_ENTITY, code, detail)


async def api_problem(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, APIError)
    headers = {}
    if error.status == HTTPStatus.UNAUTHORIZED:
        headers["WWW-Authenticate"] = "Bearer"
    if error.retry_after:
        headers["Retry-After"] = str(error.retry_after)
        headers["RateLimit-Limit"] = str(error.limit)
        headers["RateLimit-Remaining"] = "0"
    return problem(request, error.status, error.code, error.detail, headers=headers)
