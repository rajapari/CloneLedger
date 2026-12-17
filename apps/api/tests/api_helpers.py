"""Signing in as any role, for tests of the HTTP routes."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from cloneledger.auth.service import Principal, create_user, issue_token
from cloneledger.config import Settings
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import Role
from cloneledger.ids import uuid7
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine

PASSWORD = "correct horse battery"


def add_user(engine: Engine, org_id: UUID, role: Role) -> Principal:
    email = f"{role}.{uuid7()}@example.com"
    with tenant_session(engine, org_id) as session:
        user_id = create_user(session, org_id, email=email, password=PASSWORD, role=role)
    return Principal(user_id, org_id, email, role)


def headers(principal: Principal, settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(principal, settings)}"}


@dataclass(frozen=True)
class Api:
    """The API as one signed-in user sees it."""

    client: TestClient
    headers: dict[str, str]
    user: Principal

    def get(self, path: str, status: int = 200, **params: Any) -> Any:
        return self._json(self.client.get(path, params=params, headers=self.headers), status)

    def post(self, path: str, body: dict[str, Any], status: int = 201) -> Any:
        return self._json(self.client.post(path, json=body, headers=self.headers), status)

    def patch(self, path: str, body: dict[str, Any], status: int = 200) -> Any:
        return self._json(self.client.patch(path, json=body, headers=self.headers), status)

    @staticmethod
    def _json(response: Response, status: int) -> Any:
        assert response.status_code == status, response.text
        return response.json() if response.content else None
