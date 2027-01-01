"""Correcting and deleting usages that are already logged.

An edit is priced for the member who owns the usage, by somebody else, possibly
while the machine is running another print. None of that is true of a new
submission, which is what the pricing was first written for.
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest_asyncio
from httpx import AsyncClient, codes
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import User
from models.audit_log import AuditLog
from models.machine import Machine
from models.machine_type import MachineType
from models.machine_usage import MachineUsage
from models.resource import Resource
from models.resource_slot import ResourceSlot
from models.resource_usage_quantity import ResourceUsageQuantity
from schemas.enums import GenderStatsType, LogType, PronounType

# 50g at 0.05 a gram, plus a minute at 60 an hour.
PAID = Decimal("3.50")


class Shop:
    """One printer, its member, and the admin who corrects its usages."""

    def __init__(self, client, headers, session, admin_id, member_id, machine, slot_id, resource_id):
        self.client = client
        self.headers = headers
        self.session = session
        self.admin_id = admin_id
        self.member_id = member_id
        self.machine = machine
        self.slot_id = slot_id
        self.resource_id = resource_id

    async def usage(
        self, user_id: UUID, *, failed: bool = False, reprint_of: UUID | None = None
    ) -> UUID:
        usage = MachineUsage(
            machine_id=self.machine.id,
            user_id=user_id,
            duration_seconds=60,
            cost=Decimal(0) if reprint_of else PAID,
            failed=failed,
            failed_at=datetime.now(UTC) if failed else None,
            is_reprint=reprint_of is not None,
            reprint_of_id=reprint_of,
            resources_used=[
                ResourceUsageQuantity(
                    resource_id=self.resource_id,
                    is_own_material=False,
                    amount=Decimal(50),
                    cpu_at_usage=Decimal("0.05"),
                )
            ],
        )
        self.session.add(usage)
        await self.session.commit()
        return usage.id

    async def occupy(self, usage_id: UUID) -> None:
        self.machine.active_usage_id = usage_id
        await self.session.commit()

    async def edit(self, usage_id: UUID, *, amount: int = 50, duration: int = 60, **extra):
        return await self.client.post(
            f"/edit/{usage_id}",
            headers=self.headers,
            json={
                "resource_usages": {
                    str(self.slot_id): {
                        "resource_id": str(self.resource_id),
                        "amount": str(amount),
                        "is_own_material": False,
                    }
                },
                "duration_seconds": duration,
                **extra,
            },
        )

    async def delete(self, usage_id: UUID):
        return await self.client.delete(f"/usages/{usage_id}", headers=self.headers)

    async def stored(self, usage_id: UUID):
        """The usage's columns as the database has them, or None if it is gone."""
        return (
            await self.session.execute(
                select(
                    MachineUsage.cost,
                    MachineUsage.duration_seconds,
                    MachineUsage.is_reprint,
                    MachineUsage.reprint_of_id,
                ).where(MachineUsage.id == usage_id)
            )
        ).first()


@pytest_asyncio.fixture
async def shop(
    client: AsyncClient,
    session: AsyncSession,
    default_superuser: User,
    default_user_headers,
) -> Shop:
    resource = Resource(name="PLA", units="g", cost=Decimal("0.05"))
    slot = ResourceSlot(
        db_name="filament",
        display_name="Filament",
        valid_resources=[resource],
        allow_own_material=True,
        allow_empty=False,
    )
    machine = Machine(
        name="Apollo",
        type=MachineType(
            name="Prusa MK4",
            resource_slots=[slot],
            cost_per_hour=Decimal(60),
            free_reprint_limit=Decimal(100),
        ),
    )
    member = User(
        RCSID="member",
        RIN="111111111",
        first_name="Mem",
        last_name="Ber",
        major="Physics",
        gender_identity=GenderStatsType.NOTDISCLOSED,
        pronouns=PronounType.NOT_SHOWN,
        hashed_password="unused",
        is_graduating=False,
        is_rpi_staff=False,
        is_email_verified=True,
    )
    session.add_all([resource, slot, machine, member])
    await session.commit()
    return Shop(
        client, default_user_headers, session, default_superuser.id, member.id,
        machine, slot.id, resource.id,
    )


# --- editing ------------------------------------------------------------


async def test_resubmitting_a_free_reprint_leaves_it_free(shop: Shop):
    """The failure it claimed is claimed by it, which is not a reason to charge."""
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)

    response = await shop.edit(reprint, is_reprint=True)

    assert response.status_code == codes.OK, response.text
    assert await shop.stored(reprint) == (Decimal(0), 60, True, failure)


async def test_an_edited_reprint_keeps_the_failure_it_claimed(shop: Shop):
    """A newer failure also fits, and would otherwise be picked first."""
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)
    await shop.usage(shop.member_id, failed=True)

    await shop.edit(reprint, is_reprint=True)

    assert (await shop.stored(reprint)).reprint_of_id == failure


async def test_a_failure_claimed_by_another_usage_stays_claimed(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)
    await shop.usage(shop.member_id, reprint_of=failure)
    other = await shop.usage(shop.member_id)

    response = await shop.edit(other, is_reprint=True)

    assert response.status_code == codes.OK, response.text
    assert await shop.stored(other) == (PAID, 60, True, None)


async def test_a_failed_print_cannot_be_its_own_reprint(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)

    await shop.edit(failure, is_reprint=True)

    assert await shop.stored(failure) == (PAID, 60, True, None)


async def test_a_reprint_claims_the_members_failure_not_the_editors(shop: Shop):
    members = await shop.usage(shop.member_id, failed=True)
    await shop.usage(shop.admin_id, failed=True)
    usage = await shop.usage(shop.member_id)

    await shop.edit(usage, is_reprint=True)

    assert await shop.stored(usage) == (Decimal(0), 60, True, members)


async def test_the_editors_own_failure_earns_the_member_nothing(shop: Shop):
    await shop.usage(shop.admin_id, failed=True)
    usage = await shop.usage(shop.member_id)

    await shop.edit(usage, is_reprint=True)

    assert await shop.stored(usage) == (PAID, 60, True, None)


async def test_unticking_reprint_charges_and_frees_the_failure(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)

    await shop.edit(reprint)

    assert await shop.stored(reprint) == (PAID, 60, False, None)


async def test_a_usage_can_be_edited_while_the_machine_is_busy(shop: Shop):
    """Both the older usage and the one that is still running."""
    older = await shop.usage(shop.member_id)
    running = await shop.usage(shop.member_id)
    await shop.occupy(running)

    for usage in (older, running):
        response = await shop.edit(usage, amount=70)
        assert response.status_code == codes.OK, response.text
        assert (await shop.stored(usage)).cost == Decimal("4.50")


async def test_an_edited_duration_is_saved_with_its_price(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.edit(usage, duration=7200)

    assert response.status_code == codes.OK, response.text
    assert await shop.stored(usage) == (Decimal("122.50"), 7200, False, None)
    log = await shop.session.scalar(
        select(AuditLog).where(AuditLog.type == LogType.MACHINE_USAGE_EDITED)
    )
    assert log.content["old_duration_seconds"] == 60
    assert log.content["new_duration_seconds"] == 7200


# --- deleting -----------------------------------------------------------


async def test_an_ordinary_usage_can_be_deleted(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.delete(usage)

    assert response.status_code == codes.OK, response.text
    assert await shop.stored(usage) is None


async def test_an_active_usage_is_not_deleted(shop: Shop):
    usage = await shop.usage(shop.member_id)
    await shop.occupy(usage)

    response = await shop.delete(usage)

    assert response.status_code == codes.CONFLICT, response.text
    assert "Clear the machine" in response.json()["detail"]
    assert await shop.stored(usage) is not None


async def test_a_failure_with_a_free_reprint_is_not_deleted_first(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)

    response = await shop.delete(failure)

    assert response.status_code == codes.CONFLICT, response.text
    assert "Delete the reprint" in response.json()["detail"]
    assert await shop.stored(failure) is not None

    # Following the message works.
    assert (await shop.delete(reprint)).status_code == codes.OK
    assert (await shop.delete(failure)).status_code == codes.OK
