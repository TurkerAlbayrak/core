"""Dependencies that authenticate the caller."""

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from flowcore.core.deps import SessionDep, SettingsDep
from flowcore.core.errors import ForbiddenError, UnauthorizedError
from flowcore.modules.auth import service
from flowcore.modules.auth.models import User

# auto_error=False: a missing header is answered with the standard error body, not
# FastAPI's default 403.
bearer_scheme = HTTPBearer(auto_error=False, description="Access token from /auth/login")

BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]


async def get_current_user(
    session: SessionDep, settings: SettingsDep, credentials: BearerCredentials
) -> User:
    if credentials is None:
        raise UnauthorizedError
    return await service.authenticate_access_token(session, settings, credentials.credentials)


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_platform_admin(user: CurrentUser) -> User:
    if not user.is_platform_admin:
        raise ForbiddenError("Only platform admins may do this", code="auth.not_platform_admin")
    return user


PlatformAdmin = Annotated[User, Depends(get_platform_admin)]
