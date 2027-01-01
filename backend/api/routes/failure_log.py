""" Failure Log endpoints. """

from typing import Annotated, Literal
from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload, InstrumentedAttribute

from models.machine_usage import MachineUsage
from models.audit_log import AuditLog
from models.machine import Machine

from ..deps import DBSession, Limit, Offset, PermittedUserChecker
from models.user import User

from schemas.enums import Permissions, LogType
from schemas.responses import UsageFailureResponse

router = APIRouter()


def parse_faults(noticeable_fault: str | None) -> list[str]:
    """Split the fail form's comma-joined faults back into a list.

    "Other: ..." is free text that may hold commas of its own, so everything
    from it onwards is kept as one fault.
    """
    faults: list[str] = []
    parts = (noticeable_fault or "").split(",")
    for index, part in enumerate(parts):
        fault = part.strip()
        if fault.startswith("Other:"):
            faults.append(",".join(parts[index:]).strip())
            break
        if fault:
            faults.append(fault)
    return faults


@router.get("/failures")
async def get_failures(
    session: DBSession,
    current_user: Annotated[
        User, Depends(PermittedUserChecker({Permissions.CAN_VIEW_FAILURE_LOGS}))
    ],
    limit: Limit = 20,
    offset: Offset = 0,
    order_by: Literal[
        "time_started",
        "time_failed",
        "machine",
        "user_rcsid"
    ] = "time_failed",
    descending: bool = False,
) -> list[UsageFailureResponse]:

    attr_key_map: dict[str, InstrumentedAttribute] = {
        "time_started": MachineUsage.time_started,
        "time_failed": MachineUsage.failed_at,
        "machine": select(Machine.name)
        .select_from(Machine)
        .where(Machine.id == MachineUsage.machine_id)
        .as_scalar(),
        "user_rcsid": select(User.RCSID)
        .select_from(User)
        .where(User.id == MachineUsage.user_id)
        .as_scalar(),
    }

    order_determinant = attr_key_map[order_by]
    if descending:
        order_determinant = order_determinant.desc()

    failures = (
        await session.scalars(
            select(MachineUsage)
            .where(MachineUsage.failed)
            .options(selectinload(MachineUsage.user))
            .options(selectinload(MachineUsage.machine))
            # failed_at is nullable, and Postgres sorts NULLs first when
            # descending. The id breaks ties so that pages do not overlap.
            .order_by(order_determinant.nullslast(), MachineUsage.id)
            .offset(offset)
            .fetch(limit)
        )
    ).all()

    logs = dict()
    failure_logs = (
        await session.scalars(
            select(AuditLog)
            .where(AuditLog.type == LogType.MACHINE_USAGE_FAILED)
        )
    ).all()

    for log in failure_logs:
        logs[log.content["machine_usage_id"]] = log

    responses = []

    for failure in failures:
        log = logs.get(str(failure.id))
        # Logs written before the fail form collected details lack these keys.
        content = log.content if log else {}
        percentage = content.get("percentage")

        responses.append(UsageFailureResponse(
            user_rcsid=failure.user.RCSID,
            machine=failure.machine.name,
            usage_id=failure.id,
            failed_at=failure.failed_at,
            time_started=failure.time_started,
            failure_percentage=float(percentage) if percentage is not None else None,
            error_message=content.get("error_message"),
            noticeable_faults=parse_faults(content.get("noticeable_fault")),
        ))

    return responses
