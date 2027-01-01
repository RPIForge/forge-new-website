""" Machine Usage endpoints. """

from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, contains_eager, joinedload, selectinload
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import text

from models.audit_log import AuditLog
from models.machine import Machine
from models.machine_hourly_session import MachineHourlySession
from models.machine_type import MachineType
from models.machine_usage import MachineUsage
from models.resource_slot import ResourceSlot
from models.semester import Semester
from models.state import State
from models.resource_usage_quantity import ResourceUsageQuantity
from schemas.responses import ActiveHourlyResponse, UsageResponse
from schemas.requests import MachineUsageRequest

from .use_a_machine import price_request
from ..free_reprint import ALREADY_CLAIMED

from ..deps import DBSession, Limit, Offset, PermittedUserChecker
from models.user import User
from schemas.enums import Permissions, LogType

router = APIRouter()

UsageOrder = Literal["time_started", "cost", "name"]


def to_usage_response(usage: MachineUsage) -> UsageResponse:
    """Needs the usage's machine, machine type and semester already loaded."""
    return UsageResponse(
        machine_name=usage.machine.name,
        machine_type_name=usage.machine.type.name if usage.machine.type else None,
        semester=f"{usage.semester.semester_type.name.title()} {usage.semester.calendar_year}" if usage.semester else None,
        time_started=usage.time_started,
        duration=usage.duration_seconds,
        cost=usage.cost,
        failed=usage.failed,
        failed_at=usage.failed_at,
        is_reprint=usage.is_reprint,
    )


async def fetch_usages(
    session: AsyncSession,
    user_id: UUID,
    limit: int,
    offset: int,
    order_by: UsageOrder,
    descending: bool,
    semester_id: UUID | None,
    unassigned: bool,
) -> list[UsageResponse]:
    """One page of a user's usages, optionally limited to a semester or to none."""
    attr_key_map: dict[str, InstrumentedAttribute] = {
        "time_started": MachineUsage.time_started,
        "duration": MachineUsage.duration_seconds,
        "cost": MachineUsage.cost,
        "name": Machine.name,
    }
    order_determinant = attr_key_map[order_by]
    if descending:
        order_determinant = order_determinant.desc()

    query = (
        select(MachineUsage)
            .join(MachineUsage.machine)
            .options(contains_eager(MachineUsage.machine).joinedload(Machine.type))
            .options(joinedload(MachineUsage.semester))
            .where(MachineUsage.user_id == user_id)
            .order_by(order_determinant, MachineUsage.id)
            .offset(offset)
            .fetch(limit)
    )
    if semester_id is not None:
        query = query.where(MachineUsage.semester_id == semester_id)
    elif unassigned:
        query = query.where(MachineUsage.semester_id.is_(None))
    machine_usages = (await session.scalars(query)).all()

    return [to_usage_response(usage) for usage in machine_usages]


@router.get("/usages/me")
async def get_my_usages(
    session: DBSession,
    current_user: Annotated[
        User, Depends(PermittedUserChecker(set()))
    ],
    limit: Limit = 20,
    offset: Offset = 0,
    order_by: UsageOrder = "time_started",
    descending: bool = False,
    semester_id: UUID | None = None,
    unassigned: bool = False,
):
    """Fetch machine usage records for current user."""

    return await fetch_usages(
        session, current_user.id, limit, offset, order_by, descending, semester_id, unassigned
    )


@router.get("/usages/me/summary")
async def get_my_usage_summary(
    session: DBSession,
    current_user: Annotated[User, Depends(PermittedUserChecker(set()))],
):
    active_semester = await session.scalar(
        select(Semester).join(State, State.active_semester_id == Semester.id)
    )
    semesters = (
        await session.scalars(
            select(Semester).join(MachineUsage, MachineUsage.semester_id == Semester.id)
            .where(MachineUsage.user_id == current_user.id)
            .distinct()
            .order_by(Semester.calendar_year.desc(), Semester.semester_type.desc())
        )
    ).all()
    options = {semester.id: semester for semester in semesters}
    if active_semester is not None:
        options.setdefault(active_semester.id, active_semester)

    has_unassigned = await session.scalar(
        select(exists().where(
            MachineUsage.user_id == current_user.id,
            MachineUsage.semester_id.is_(None),
        ))
    )
    spending = []
    if active_semester is not None:
        machine_name = func.coalesce(MachineType.name, Machine.name)
        spending = (await session.execute(
            select(machine_name, func.sum(MachineUsage.cost))
            .select_from(MachineUsage)
            .join(MachineUsage.machine)
            .outerjoin(Machine.type)
            .where(
                MachineUsage.user_id == current_user.id,
                MachineUsage.semester_id == active_semester.id,
            )
            .group_by(machine_name)
            .order_by(func.sum(MachineUsage.cost).desc(), machine_name)
        )).all()

    return {
        "active_semester_id": active_semester.id if active_semester else None,
        "semesters": [
            {"id": semester.id, "label": f"{semester.semester_type.name.title()} {semester.calendar_year}"}
            for semester in options.values()
        ],
        "has_unassigned": has_unassigned,
        "spending": [{"machine": machine, "cost": cost} for machine, cost in spending],
    }


@router.get("/usages/current/me")
async def get_my_current_usages(
    session: DBSession,
    current_user: Annotated[
        User, Depends(PermittedUserChecker(set()))
    ],
):
    """Fetch current machine usages for current user."""

    machine_usages = (
        await session.scalars(
            select(MachineUsage)
            .join(MachineUsage.machine)
            .options(contains_eager(MachineUsage.machine).joinedload(Machine.type))
            .options(joinedload(MachineUsage.semester))
            .where(MachineUsage.user_id == current_user.id)
            .where(Machine.active_usage)
        )
    ).all()

    hourly_sessions = (await session.execute(
        select(MachineHourlySession, Machine.name)
        .join(Machine, Machine.id == MachineHourlySession.machine_id)
        .where(MachineHourlySession.user_id == current_user.id)
        .order_by(MachineHourlySession.started_at.desc())
    )).all()

    return [
        to_usage_response(usage)
        for usage in machine_usages
    ] + [
        ActiveHourlyResponse(
            machine_id=hourly.machine_id, machine_name=name, time_started=hourly.started_at,
            semester=None, duration=0, cost=0,
        )
        for hourly, name in hourly_sessions
    ]

@router.get("/usages/{user_id}")
async def get_usages(
    session: DBSession,
    current_user: Annotated[User, Depends(PermittedUserChecker({Permissions.CAN_SEE_MACHINE_USAGES}))],
    user_id: UUID,
    limit: Limit = 20,
    offset: Offset = 0,
    order_by: UsageOrder = "time_started",
    descending: bool = False,
    semester_id: UUID | None = None,
    unassigned: bool = False,
):
    return await fetch_usages(
        session, user_id, limit, offset, order_by, descending, semester_id, unassigned
    )

@router.post("/edit/{usage_id}")
async def edit_usage(
    session: DBSession,
    usage_id: UUID,
    request: MachineUsageRequest,
    current_user: Annotated[
        User, Depends(PermittedUserChecker({Permissions.CAN_EDIT_MACHINE_USAGES}))
    ]
):
    usage = await session.scalar(
        select(MachineUsage).where(MachineUsage.id == usage_id)
        .options(selectinload(MachineUsage.user))
        .options(selectinload(MachineUsage.resources_used))
    )
    if not usage:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Machine usage with provided ID not found",
        )

    needsLog = False
    logContent = dict()
    logContent["target_user"] = usage.user.RCSID
    logContent["current_user"] = current_user.RCSID

    # Locked like a new booking, so two submissions do not race for a failure.
    machine = await session.scalar(
        select(Machine)
        .where(Machine.id == usage.machine_id)
        .options(
            selectinload(Machine.type)
            .selectinload(MachineType.resource_slots)
            .selectinload(ResourceSlot.valid_resources)
        )
        .with_for_update(key_share=True)
    )
    if machine.type.manual_hourly or machine.type.manual_materials:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Usages logged from an open session can't be edited.",
        )

    quantities, total_cost, reprint_of, _ = await price_request(
        session, machine, request, usage.user_id, editing=usage
    )
    if usage.resources_used != quantities:
        for resource in usage.resources_used:
            await session.delete(resource)
        usage.resources_used = quantities
    if usage.cost != total_cost:
        logContent["old_price"] = str(usage.cost)
        logContent["new_price"] = str(total_cost)
        needsLog = True
        usage.cost = total_cost
    if usage.duration_seconds != request.duration_seconds:
        logContent["old_duration_seconds"] = usage.duration_seconds
        logContent["new_duration_seconds"] = request.duration_seconds
        needsLog = True
        usage.duration_seconds = request.duration_seconds
    usage.is_reprint = request.is_reprint
    usage.reprint_of = reprint_of

    session.add(usage)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        if reprint_of is None:
            raise
        # The unique constraint on reprint_of_id caught a free reprint granted
        # against a failure another submission claimed between the pick and
        # this commit. Nothing was written, and submitting again takes the
        # next failure.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ALREADY_CLAIMED,
        )
    await session.refresh(usage)

    if needsLog:
        audit_log = AuditLog(
            type=LogType.MACHINE_USAGE_EDITED,
            content=logContent,
        )
        session.add(audit_log)
        await session.commit()


@router.delete("/usages/{usage_id}")
async def delete_usage(
    session: DBSession,
    usage_id: UUID,
    current_user: Annotated[
        User, Depends(PermittedUserChecker({Permissions.CAN_DELETE_MACHINE_USAGES}))
    ]
):
    usage = await session.scalar(
        select(MachineUsage).where(MachineUsage.id == usage_id)
        .options(selectinload(MachineUsage.user))
        .options(selectinload(MachineUsage.resources_used))
        # Held so that nobody claims a reprint against it between check and delete.
        .with_for_update()
    )
    if not usage:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Machine usage with provided ID not found",
        )

    active_on = await session.scalar(
        select(Machine.name).where(Machine.active_usage_id == usage.id)
    )
    if active_on is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This usage is still active on {active_on}. Clear the machine before deleting it.",
        )
    if await session.scalar(select(exists().where(MachineUsage.reprint_of_id == usage.id))):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A free reprint was given for this failed print. Delete the reprint before deleting it.",
        )

    for resource in usage.resources_used:
        await session.delete(resource)
    await session.delete(usage)

    audit_log = AuditLog(
        type=LogType.MACHINE_USAGE_DELETED,
        content={"usage_cost": str(usage.cost), "target_user": usage.user.RCSID, "current_user": current_user.RCSID}
    )
    session.add(audit_log)
    await session.commit()