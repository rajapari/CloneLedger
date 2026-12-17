"""Setup: places, crops, protocols, workers and logins."""

from typing import Annotated, Self
from uuid import UUID
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AfterValidator, EmailStr, Field, SecretStr, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from cloneledger.api.common import (
    Body,
    Name,
    SetupEdit,
    SetupView,
    View,
    add_row,
    edit_row,
    find_row,
    list_rows,
)
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.auth.policy import Permission, is_allowed
from cloneledger.auth.service import MIN_PASSWORD_LENGTH, Principal, create_user, hash_password
from cloneledger.db.models import (
    Crop,
    Genotype,
    Location,
    Protocol,
    ProtocolStage,
    Site,
    UserAccount,
    Worker,
    Zone,
)
from cloneledger.domain.enums import LocationType, Role, Stage, ZoneType
from cloneledger.domain.setup import can_contain, check_stages, preserves_generation_by_default
from cloneledger.ids import new_label_code

router = APIRouter(tags=["setup"])

CAN_VIEW = [Depends(requires(Permission.VIEW_PRODUCTION))]
CAN_MANAGE = [Depends(requires(Permission.MANAGE_SETUP))]
UserManager = Annotated[Principal, Depends(requires(Permission.MANAGE_USERS))]


def check_timezone(name: str) -> str:
    if name not in available_timezones():
        raise ValueError("unknown time zone")
    return name


# Sites, zones and locations


class SiteCreate(Body):
    name: Name
    timezone: Annotated[str, AfterValidator(check_timezone)] = "Asia/Kolkata"


class SiteView(SetupView):
    timezone: str


@router.get("/sites", dependencies=CAN_VIEW)
def list_sites(session: TenantSessionDep) -> list[SiteView]:
    return [SiteView.model_validate(row) for row in list_rows(session, Site)]


@router.post("/sites", status_code=201, dependencies=CAN_MANAGE)
def create_site(body: SiteCreate, session: TenantSessionDep) -> SiteView:
    return SiteView.model_validate(add_row(session, Site, **body.model_dump()))


@router.patch("/sites/{site_id}", dependencies=CAN_MANAGE)
def edit_site(site_id: UUID, body: SetupEdit, session: TenantSessionDep) -> SiteView:
    return SiteView.model_validate(edit_row(session, Site, site_id, body))


class ZoneCreate(Body):
    site_id: UUID
    type: ZoneType
    name: Name


class ZoneView(SetupView):
    site_id: UUID
    type: ZoneType


@router.get("/zones", dependencies=CAN_VIEW)
def list_zones(session: TenantSessionDep, site_id: UUID | None = None) -> list[ZoneView]:
    return [ZoneView.model_validate(row) for row in list_rows(session, Zone, site_id=site_id)]


@router.post("/zones", status_code=201, dependencies=CAN_MANAGE)
def create_zone(body: ZoneCreate, session: TenantSessionDep) -> ZoneView:
    return ZoneView.model_validate(add_row(session, Zone, **body.model_dump()))


@router.patch("/zones/{zone_id}", dependencies=CAN_MANAGE)
def edit_zone(zone_id: UUID, body: SetupEdit, session: TenantSessionDep) -> ZoneView:
    return ZoneView.model_validate(edit_row(session, Zone, zone_id, body))


class LocationCreate(Body):
    zone_id: UUID
    parent_id: UUID | None = None
    type: LocationType
    name: Name


class LocationView(SetupView):
    zone_id: UUID
    parent_id: UUID | None
    type: LocationType
    code: str


@router.get("/locations", dependencies=CAN_VIEW)
def list_locations(
    session: TenantSessionDep, zone_id: UUID | None = None, type: LocationType | None = None
) -> list[LocationView]:
    rows = list_rows(session, Location, zone_id=zone_id, type=type)
    return [LocationView.model_validate(row) for row in rows]


@router.post("/locations", status_code=201, dependencies=CAN_MANAGE)
def create_location(body: LocationCreate, session: TenantSessionDep) -> LocationView:
    parent_type = None
    if body.parent_id is not None:
        parent = session.get(Location, (session.info["org_id"], body.parent_id))
        if parent is None or parent.zone_id != body.zone_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="parent_not_in_zone")
        parent_type = LocationType(parent.type)
    if not can_contain(parent_type, body.type):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_parent_type")
    row = add_row(session, Location, code=new_label_code(), **body.model_dump())
    return LocationView.model_validate(row)


@router.patch("/locations/{location_id}", dependencies=CAN_MANAGE)
def edit_location(location_id: UUID, body: SetupEdit, session: TenantSessionDep) -> LocationView:
    return LocationView.model_validate(edit_row(session, Location, location_id, body))


# Crops and genotypes


class CropCreate(Body):
    name: Name
    scientific_name: Name | None = None


class CropView(SetupView):
    scientific_name: str | None


@router.get("/crops", dependencies=CAN_VIEW)
def list_crops(session: TenantSessionDep) -> list[CropView]:
    return [CropView.model_validate(row) for row in list_rows(session, Crop)]


@router.post("/crops", status_code=201, dependencies=CAN_MANAGE)
def create_crop(body: CropCreate, session: TenantSessionDep) -> CropView:
    return CropView.model_validate(add_row(session, Crop, **body.model_dump()))


@router.patch("/crops/{crop_id}", dependencies=CAN_MANAGE)
def edit_crop(crop_id: UUID, body: SetupEdit, session: TenantSessionDep) -> CropView:
    return CropView.model_validate(edit_row(session, Crop, crop_id, body))


class GenotypeCreate(Body):
    crop_id: UUID
    name: Name


class GenotypeView(SetupView):
    crop_id: UUID


@router.get("/genotypes", dependencies=CAN_VIEW)
def list_genotypes(session: TenantSessionDep, crop_id: UUID | None = None) -> list[GenotypeView]:
    rows = list_rows(session, Genotype, crop_id=crop_id)
    return [GenotypeView.model_validate(row) for row in rows]


@router.post("/genotypes", status_code=201, dependencies=CAN_MANAGE)
def create_genotype(body: GenotypeCreate, session: TenantSessionDep) -> GenotypeView:
    return GenotypeView.model_validate(add_row(session, Genotype, **body.model_dump()))


@router.patch("/genotypes/{genotype_id}", dependencies=CAN_MANAGE)
def edit_genotype(genotype_id: UUID, body: SetupEdit, session: TenantSessionDep) -> GenotypeView:
    return GenotypeView.model_validate(edit_row(session, Genotype, genotype_id, body))


# Protocols


class ProtocolStageBody(Body):
    stage: Stage
    recipe_version_id: UUID | None = None
    expected_days: Annotated[int, Field(gt=0, le=3_650)]
    generation_preserving: bool | None = None
    """Left out: every stage except multiplication keeps the generation."""


class ProtocolCreate(Body):
    """The stages are fixed once created. To change them, add a new protocol."""

    genotype_id: UUID
    name: Name
    max_generation: Annotated[int, Field(ge=0, le=1_000)] | None = None
    stages: Annotated[list[ProtocolStageBody], Field(max_length=20)]

    @model_validator(mode="after")
    def _stages(self) -> Self:
        check_stages([item.stage for item in self.stages])
        return self


class ProtocolStageView(Body):
    stage: Stage
    recipe_version_id: UUID | None
    expected_days: int
    generation_preserving: bool


class ProtocolView(SetupView):
    genotype_id: UUID
    max_generation: int | None
    stages: list[ProtocolStageView] = Field(default_factory=list)


def _protocol_views(session: Session, rows: list[Protocol]) -> list[ProtocolView]:
    views = {row.id: ProtocolView.model_validate(row) for row in rows}
    stages = session.execute(
        select(ProtocolStage)
        .where(ProtocolStage.protocol_id.in_(views))
        .order_by(ProtocolStage.position)
    ).scalars()
    for item in stages:
        views[item.protocol_id].stages.append(
            ProtocolStageView.model_validate(item, from_attributes=True)
        )
    return list(views.values())


@router.get("/protocols", dependencies=CAN_VIEW)
def list_protocols(
    session: TenantSessionDep, genotype_id: UUID | None = None
) -> list[ProtocolView]:
    return _protocol_views(session, list_rows(session, Protocol, genotype_id=genotype_id))


@router.post("/protocols", status_code=201, dependencies=CAN_MANAGE)
def create_protocol(body: ProtocolCreate, session: TenantSessionDep) -> ProtocolView:
    protocol = add_row(session, Protocol, **body.model_dump(exclude={"stages"}))
    for position, item in enumerate(body.stages, start=1):
        preserving = item.generation_preserving
        if preserving is None:
            preserving = preserves_generation_by_default(item.stage)
        session.add(
            ProtocolStage(
                org_id=protocol.org_id,
                protocol_id=protocol.id,
                position=position,
                stage=item.stage,
                recipe_version_id=item.recipe_version_id,
                expected_days=item.expected_days,
                generation_preserving=preserving,
            )
        )
    session.flush()
    return _protocol_views(session, [protocol])[0]


@router.patch("/protocols/{protocol_id}", dependencies=CAN_MANAGE)
def edit_protocol(protocol_id: UUID, body: SetupEdit, session: TenantSessionDep) -> ProtocolView:
    return _protocol_views(session, [edit_row(session, Protocol, protocol_id, body)])[0]


# Workers and logins


class WorkerCreate(Body):
    name: Name


class WorkerView(SetupView):
    badge_code: str


@router.get("/workers", dependencies=CAN_VIEW)
def list_workers(session: TenantSessionDep) -> list[WorkerView]:
    return [WorkerView.model_validate(row) for row in list_rows(session, Worker)]


@router.post("/workers", status_code=201, dependencies=CAN_MANAGE)
def create_worker(body: WorkerCreate, session: TenantSessionDep) -> WorkerView:
    """A worker needs no login; a supervisor can record on their behalf."""
    row = add_row(session, Worker, name=body.name, badge_code=new_label_code())
    return WorkerView.model_validate(row)


@router.patch("/workers/{worker_id}", dependencies=CAN_MANAGE)
def edit_worker(worker_id: UUID, body: SetupEdit, session: TenantSessionDep) -> WorkerView:
    return WorkerView.model_validate(edit_row(session, Worker, worker_id, body))


Password = Annotated[SecretStr, Field(min_length=MIN_PASSWORD_LENGTH, max_length=1_000)]


class UserCreate(Body):
    email: EmailStr
    password: Password
    role: Role
    worker_id: UUID | None = None


class UserEdit(Body):
    role: Role | None = None
    password: Password | None = None
    is_active: bool | None = None


class UserView(View):
    email: str
    role: Role
    worker_id: UUID | None
    is_active: bool


def _check_owner_change(principal: Principal, *roles: str | None) -> None:
    """Only an owner may create an owner or change one."""
    if Role.OWNER in roles and not is_allowed(principal.role, Permission.MANAGE_ORGANIZATION):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="owner_required")


@router.get("/users")
def list_users(session: TenantSessionDep, _: UserManager) -> list[UserView]:
    return [
        UserView.model_validate(row) for row in list_rows(session, UserAccount, order_by="email")
    ]


@router.post("/users", status_code=201)
def add_user(body: UserCreate, session: TenantSessionDep, principal: UserManager) -> UserView:
    _check_owner_change(principal, body.role)
    user_id = create_user(
        session,
        principal.org_id,
        email=body.email,
        password=body.password.get_secret_value(),
        role=body.role,
        worker_id=body.worker_id,
    )
    return UserView.model_validate(find_row(session, UserAccount, user_id))


@router.patch("/users/{user_id}")
def edit_user(
    user_id: UUID, body: UserEdit, session: TenantSessionDep, principal: UserManager
) -> UserView:
    user = find_row(session, UserAccount, user_id)
    _check_owner_change(principal, user.role, body.role)
    if user_id == principal.user_id and (body.role or body.is_active is False):
        # Otherwise the last owner could lock the organization out.
        raise HTTPException(status.HTTP_409_CONFLICT, detail="cannot_change_own_access")
    if body.role is not None:
        user.role = body.role.value
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.password is not None:
        user.password_hash = hash_password(body.password.get_secret_value())
    session.flush()
    return UserView.model_validate(user)
