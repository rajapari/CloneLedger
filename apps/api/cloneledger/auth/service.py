"""Accounts, password login and access tokens.

Technicians will use a badge and PIN on an enrolled device (section 7.2, Phase 1). This
module covers the email login of supervisors and above.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cloneledger.config import Settings
from cloneledger.db.models import Organization, UserAccount, Worker
from cloneledger.db.session import set_local, tenant_session
from cloneledger.domain.enums import Role
from cloneledger.ids import new_label_code, uuid7

MIN_PASSWORD_LENGTH = 10
_ALGORITHM = "HS256"
_hasher = PasswordHasher()
# Checked when the email is unknown, so that both cases take the same time.
_UNKNOWN_USER_HASH = _hasher.hash("no account has this password")


@dataclass(frozen=True, slots=True)
class Principal:
    """The signed-in user, loaded fresh on every request."""

    user_id: UUID
    org_id: UUID
    email: str
    role: Role


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"the password needs at least {MIN_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def create_organization(engine: Engine, name: str) -> UUID:
    org_id = uuid7()
    with tenant_session(engine, org_id) as session:
        session.add(Organization(id=org_id, name=name))
    return org_id


def create_worker(session: Session, org_id: UUID, name: str) -> UUID:
    worker = Worker(org_id=org_id, id=uuid7(), name=name, badge_code=new_label_code())
    session.add(worker)
    session.flush()
    return worker.id


def create_user(
    session: Session,
    org_id: UUID,
    *,
    email: str,
    password: str,
    role: Role,
    worker_id: UUID | None = None,
) -> UUID:
    user = UserAccount(
        org_id=org_id,
        id=uuid7(),
        email=_normalize_email(email),
        password_hash=hash_password(password),
        role=role.value,
        worker_id=worker_id,
    )
    session.add(user)
    session.flush()
    return user.id


def authenticate(engine: Engine, email: str, password: str) -> Principal | None:
    email = _normalize_email(email)
    with Session(engine) as session, session.begin():
        # The organization is not known yet. This setting opens exactly one account row to
        # the login policy of row-level security (ADR 0005).
        set_local(session, "app.login_email", email)
        user = session.execute(
            select(UserAccount).where(UserAccount.email == email)
        ).scalar_one_or_none()
        principal = None if user is None or not user.is_active else _principal(user)
        password_hash = _UNKNOWN_USER_HASH if user is None else user.password_hash
    try:
        _hasher.verify(password_hash, password)
    except Argon2Error:
        return None
    return principal


def load_principal(engine: Engine, org_id: UUID, user_id: UUID) -> Principal | None:
    with tenant_session(engine, org_id) as session:
        user = session.get(UserAccount, (org_id, user_id))
        return None if user is None or not user.is_active else _principal(user)


def issue_token(principal: Principal, settings: Settings) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(principal.user_id),
        "org": str(principal.org_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=_ALGORITHM)


def read_token(token: str, settings: Settings) -> tuple[UUID, UUID] | None:
    """The organization and user IDs of a valid token."""
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[_ALGORITHM],
            options={"require": ["exp", "sub", "org"]},
        )
        return UUID(claims["org"]), UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None


def _principal(user: UserAccount) -> Principal:
    return Principal(user_id=user.id, org_id=user.org_id, email=user.email, role=Role(user.role))


def _normalize_email(email: str) -> str:
    return email.strip().lower()
