from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, SecretStr

from cloneledger.api.deps import EngineDep, PrincipalDep, SettingsDep
from cloneledger.auth.service import authenticate, issue_token
from cloneledger.domain.enums import Role

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: SecretStr = Field(max_length=1_000)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105


class CurrentUser(BaseModel):
    id: UUID
    org_id: UUID
    email: str
    role: Role


@router.post("/login")
def login(body: LoginRequest, engine: EngineDep, settings: SettingsDep) -> LoginResponse:
    principal = authenticate(engine, body.email, body.password.get_secret_value())
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")
    return LoginResponse(access_token=issue_token(principal, settings))


@router.get("/me")
def me(principal: PrincipalDep) -> CurrentUser:
    return CurrentUser(
        id=principal.user_id,
        org_id=principal.org_id,
        email=principal.email,
        role=principal.role,
    )
