"""Request dependencies: the signed-in user and their tenant-scoped transaction."""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from cloneledger.auth.policy import Permission, is_allowed
from cloneledger.auth.service import Principal, load_principal, read_token
from cloneledger.config import Settings
from cloneledger.db.session import tenant_session

_bearer = HTTPBearer(auto_error=False)


def get_engine(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


EngineDep = Annotated[Engine, Depends(get_engine)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


def get_principal(
    engine: EngineDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    ids = read_token(credentials.credentials, settings) if credentials else None
    principal = load_principal(engine, *ids) if ids else None
    if principal is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="not_authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def requires(permission: Permission) -> Callable[[Principal], Principal]:
    def check(principal: PrincipalDep) -> Principal:
        if not is_allowed(principal.role, permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_allowed")
        return principal

    return check


def get_tenant_session(engine: EngineDep, principal: PrincipalDep) -> Iterator[Session]:
    with tenant_session(engine, principal.org_id) as session:
        yield session


# Function scope commits before the response is sent, so a client never sees success for a
# transaction that then fails.
TenantSessionDep = Annotated[Session, Depends(get_tenant_session, scope="function")]
