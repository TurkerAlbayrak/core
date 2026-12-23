"""Application errors and the handlers that render them as the standard error body.

Every error response has the shape::

    {"error": {"code": "resource.not_found", "message": "...", "details": [], "request_id": "..."}}
"""

from collections.abc import Mapping
from typing import Any, ClassVar

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from flowcore.core.logging import get_logger
from flowcore.core.middleware import REQUEST_ID_HEADER

logger = get_logger(__name__)


class ErrorDetail(BaseModel):
    message: str
    loc: list[str | int] | None = None
    type: str | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class AppError(Exception):
    """Base class for errors that are safe to show to the client."""

    status_code: ClassVar[int] = status.HTTP_500_INTERNAL_SERVER_ERROR
    headers: ClassVar[Mapping[str, str] | None] = None
    code: str = "internal"
    message: str = "Internal server error"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.details = details or []
        super().__init__(self.message)


class BadRequestError(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "request.invalid"
    message = "Invalid request"


class UnauthorizedError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    # RFC 9110: every 401 names the authentication scheme it expects.
    headers: ClassVar[Mapping[str, str] | None] = {"WWW-Authenticate": "Bearer"}
    code = "auth.invalid_credentials"
    message = "Authentication required"


class ForbiddenError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "auth.forbidden"
    message = "Not allowed"


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "resource.not_found"
    message = "Resource not found"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"
    message = "Conflict with the current state of the resource"


class UnprocessableError(AppError):
    """Well-formed request whose content breaks a business rule (e.g. an invalid workflow)."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "request.unprocessable"
    message = "The request content is not valid"


# Codes for errors raised by the framework itself (unknown route, wrong method, ...).
_HTTP_ERROR_CODES = {
    status.HTTP_400_BAD_REQUEST: "request.invalid",
    status.HTTP_401_UNAUTHORIZED: "auth.invalid_credentials",
    status.HTTP_403_FORBIDDEN: "auth.forbidden",
    status.HTTP_404_NOT_FOUND: "resource.not_found",
    status.HTTP_405_METHOD_NOT_ALLOWED: "request.method_not_allowed",
}


# PostgreSQL refuses NUL in text (22021) and \u0000 in jsonb (22P05). JSON allows both,
# so any string field of a request body can carry one; it is the client's mistake.
_NUL_SQLSTATES = frozenset({"22021", "22P05"})


def _error_response(
    request: Request,
    status_code: int,
    *,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    request_id: str | None = getattr(request.state, "request_id", None)
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details or [], request_id=request_id)
    )
    response = JSONResponse(body.model_dump(mode="json"), status_code=status_code, headers=headers)
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    return response


def _render(request: Request, exc: Exception) -> JSONResponse:
    match exc:
        case AppError():
            return _error_response(
                request,
                exc.status_code,
                code=exc.code,
                message=exc.message,
                details=exc.details,
                headers=exc.headers,
            )
        case RequestValidationError():
            details = [
                ErrorDetail(message=error["msg"], loc=list(error["loc"]), type=error["type"])
                for error in jsonable_encoder(exc.errors())
            ]
            return _error_response(
                request,
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="request.validation_failed",
                message="Request validation failed",
                details=details,
            )
        case DBAPIError() if getattr(exc.orig, "sqlstate", None) in _NUL_SQLSTATES:
            return _error_response(
                request,
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="request.nul_character",
                message="Text must not contain NUL characters (\\u0000)",
            )
        case StarletteHTTPException():
            return _error_response(
                request,
                exc.status_code,
                code=_HTTP_ERROR_CODES.get(exc.status_code, f"http.{exc.status_code}"),
                message=str(exc.detail),
                headers=exc.headers,
            )
        case _:
            # Details stay in the log; the client only gets the request id to report.
            logger.exception(
                "unhandled_error",
                request_id=getattr(request.state, "request_id", None),
                method=request.method,
                path=request.url.path,
            )
            return _error_response(
                request,
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                code=AppError.code,
                message=AppError.message,
            )


async def _handle_exception(request: Request, exc: Exception) -> JSONResponse:
    return _render(request, exc)


def register_exception_handlers(app: FastAPI) -> None:
    # A handler for Exception itself runs in Starlette's outermost middleware, which
    # re-raises after responding; DBAPIError gets its own so NUL errors are just a 422.
    handled = (AppError, RequestValidationError, StarletteHTTPException, DBAPIError, Exception)
    for exc_class in handled:
        app.add_exception_handler(exc_class, _handle_exception)


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
    "default": {"model": ErrorResponse},
}
"""Pass as ``responses=`` on routers so OpenAPI documents the error body."""
