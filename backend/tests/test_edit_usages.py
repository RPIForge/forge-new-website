"""Correcting and deleting usages that are already logged.

An edit is priced for the member who owns the usage, by somebody else, possibly
while the machine is running another print. None of that is true of a new
submission, which is what the pricing was first written for.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient, codes
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models import User
from models.audit_log import AuditLog
from models.machine import Machine
from models.machine_type import MachineType
from models.machine_usage import MachineUsage
from models.resource import Resource
from models.resource_slot import ResourceSlot
from models.resource_usage_quantity import ResourceUsageQuantity
from models.semester import Semester
from models.state import State
from schemas.enums import GenderStatsType, LogType, PronounType, SemesterType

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
        self.clock = datetime(2026, 12, 1, tzinfo=UTC)

    async def usage(
        self, user_id: UUID, *, failed: bool = False, reprint_of: UUID | None = None
    ) -> UUID:
        """Log a 50g, one-minute usage. Each starts an hour after the last."""
        self.clock += timedelta(hours=1)
        usage = MachineUsage(
            time_started=self.clock,
            machine_id=self.machine.id,
            user_id=user_id,
            duration_seconds=60,
            cost=Decimal(0) if reprint_of else PAID,
            failed=failed,
            failed_at=self.clock if failed else None,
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
    semester = Semester(semester_type=SemesterType.FALL, calendar_year=2026)
    session.add_all([resource, slot, machine, member, State(active_semester=semester)])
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
    await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)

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


async def raise_prices(shop: Shop) -> None:
    resource = await shop.session.get(Resource, shop.resource_id)
    machine_type = await shop.session.get(MachineType, shop.machine.type_id)
    resource.cost = Decimal("0.08")
    machine_type.cost_per_hour = Decimal(90)
    await shop.session.commit()


async def test_an_edit_keeps_the_prices_the_print_was_charged_at(shop: Shop):
    """New prices are for new prints, whichever part of an old one is corrected."""
    usage = await shop.usage(shop.member_id)
    await raise_prices(shop)

    for change, cost in (
        ({}, PAID),
        ({"duration": 120}, Decimal("4.50")),
        ({"duration": 120, "amount": 70}, Decimal("5.50")),
        ({}, PAID),
    ):
        response = await shop.edit(usage, **change)
        assert response.status_code == codes.OK, response.text
        assert (await shop.stored(usage)).cost == cost


async def test_a_print_billed_by_material_is_not_charged_for_time(shop: Shop):
    usage = await shop.usage(shop.member_id)
    row = await shop.session.get(MachineUsage, usage)
    row.duration_seconds, row.cost = 0, Decimal("2.50")
    await shop.session.commit()

    await shop.edit(usage, duration=3600, amount=70)

    assert (await shop.stored(usage)).cost == Decimal("3.50")


async def test_a_print_cannot_claim_a_failure_that_came_after_it(shop: Shop):
    usage = await shop.usage(shop.member_id)
    await shop.usage(shop.member_id, failed=True)

    await shop.edit(usage, is_reprint=True)

    assert await shop.stored(usage) == (PAID, 60, True, None)


async def test_a_failure_that_earned_a_reprint_cannot_be_free_itself(shop: Shop):
    """Otherwise one paid print would cover two free ones."""
    await shop.usage(shop.member_id, failed=True)
    failure = await shop.usage(shop.member_id, failed=True)
    await shop.usage(shop.member_id, reprint_of=failure)

    response = await shop.edit(failure, is_reprint=True)

    assert "already given for this print" in response.json()["reprint_note"]
    assert await shop.stored(failure) == (PAID, 60, True, None)


async def test_saving_twice_at_once_records_the_materials_once(shop: Shop):
    usage = await shop.usage(shop.member_id)

    responses = await asyncio.gather(*(shop.edit(usage, amount=70) for _ in range(4)))

    assert [response.status_code for response in responses] == [codes.OK] * 4
    used = await shop.session.execute(
        select(func.count(), func.sum(ResourceUsageQuantity.amount)).where(
            ResourceUsageQuantity.machine_usage_id == usage
        )
    )
    assert used.one() == (1, Decimal(70))


async def test_the_editor_is_told_what_the_member_would_be(shop: Shop):
    """The cost, whether the reprint was free, and why not when it was not."""
    await shop.usage(shop.member_id, failed=True)
    usage = await shop.usage(shop.member_id)

    refused = (await shop.edit(usage, amount=80, is_reprint=True)).json()
    assert Decimal(refused["cost"]) == Decimal("5.00")
    assert refused["free_reprint"] is False
    assert "within 10.0g" in refused["reprint_note"]

    granted = (await shop.edit(usage, is_reprint=True)).json()
    assert Decimal(granted["cost"]) == 0
    assert granted["free_reprint"] is True
    assert granted["reprint_note"] is None


async def add_resource(shop: Shop, name: str) -> UUID:
    """Another 0.05 a gram filament for the same slot."""
    resource = Resource(name=name, units="g", cost=Decimal("0.05"))
    slot = await shop.session.get(ResourceSlot, shop.slot_id)
    await shop.session.refresh(slot, ["valid_resources"])
    slot.valid_resources.append(resource)
    await shop.session.commit()
    return resource.id


async def test_a_print_can_keep_material_the_machine_no_longer_offers(shop: Shop):
    usage = await shop.usage(shop.member_id)
    replacement = await add_resource(shop, "PETG")
    slot = await shop.session.get(ResourceSlot, shop.slot_id)
    slot.valid_resources = [r for r in slot.valid_resources if r.id == replacement]
    await shop.session.commit()

    response = await shop.edit(usage, amount=70)

    assert response.status_code == codes.OK, response.text
    assert (await shop.stored(usage)).cost == Decimal("4.50")
    # Only for a print that used it: others choose from what is offered now.
    other = await shop.usage(shop.member_id)
    shop_resource, shop.resource_id = shop.resource_id, replacement
    assert (await shop.edit(other)).status_code == codes.OK
    shop.resource_id = shop_resource
    assert (await shop.edit(other)).status_code == codes.BAD_REQUEST


async def test_a_print_can_keep_material_from_a_slot_that_is_gone(shop: Shop):
    """With the slot gone there is no slot ID to send, so its own ID will do."""
    usage = await shop.usage(shop.member_id)
    machine_type = await shop.session.get(MachineType, shop.machine.type_id)
    machine_type.resource_slots = []
    await shop.session.commit()
    shop.slot_id = shop.resource_id

    response = await shop.edit(usage, amount=70)

    assert response.status_code == codes.OK, response.text
    assert (await shop.stored(usage)).cost == Decimal("4.50")


async def test_a_print_still_has_to_say_what_it_used(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.edit(usage, resource_usages={})

    assert response.status_code == codes.BAD_REQUEST, response.text


async def test_ordinary_prints_are_editable_once_the_type_uses_open_sessions(shop: Shop):
    usage = await shop.usage(shop.member_id)
    machine_type = await shop.session.get(MachineType, shop.machine.type_id)
    machine_type.manual_hourly = True
    await shop.session.commit()

    response = await shop.edit(usage, amount=70)

    assert response.status_code == codes.OK, response.text
    assert (await shop.stored(usage)).cost == Decimal("4.50")


async def test_an_hourly_session_can_be_corrected(shop: Shop):
    """It was billed for time alone, so it names no material."""
    machine_type = await shop.session.get(MachineType, shop.machine.type_id)
    machine_type.manual_hourly = True
    session_usage = MachineUsage(
        machine_id=shop.machine.id, user_id=shop.member_id,
        duration_seconds=3600, cost=Decimal(60),
    )
    shop.session.add(session_usage)
    await shop.session.commit()

    response = await shop.edit(session_usage.id, duration=1800, resource_usages={})

    assert response.status_code == codes.OK, response.text
    assert await shop.stored(session_usage.id) == (Decimal(30), 1800, False, None)


async def test_a_material_session_stays_untimed(shop: Shop):
    usage = await shop.usage(shop.member_id)
    row = await shop.session.get(MachineUsage, usage)
    row.duration_seconds, row.cost = 0, Decimal("2.50")
    await shop.session.commit()

    for duration in (0, 3600):
        response = await shop.edit(usage, duration=duration)
        assert response.status_code == codes.OK, response.text
        assert await shop.stored(usage) == (Decimal("2.50"), 0, False, None)


async def test_a_timed_print_cannot_lose_its_duration(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.edit(usage, duration=0)

    assert response.status_code == codes.UNPROCESSABLE_ENTITY, response.text


# --- what is logged and listed -------------------------------------------


async def logs(shop: Shop, kind: LogType) -> list[dict]:
    return list(
        await shop.session.scalars(
            select(AuditLog.content).where(AuditLog.type == kind).order_by(AuditLog.time_created)
        )
    )


async def test_an_edit_logs_which_usage_changed_and_how(shop: Shop):
    """Swapping one filament for another at the same price is a change too."""
    failure = await shop.usage(shop.member_id, failed=True)
    usage = await shop.usage(shop.member_id)
    original, shop.resource_id = shop.resource_id, await add_resource(shop, "PETG")

    await shop.edit(usage)
    await shop.edit(usage, is_reprint=True)

    material, reprint = await logs(shop, LogType.MACHINE_USAGE_EDITED)
    assert material["machine_usage_id"] == reprint["machine_usage_id"] == str(usage)
    assert material["target_user"] == "member"
    assert [line["resource_id"] for line in material["old_materials"]] == [str(original)]
    assert [line["name"] for line in material["new_materials"]] == ["PETG"]
    assert "old_price" not in material
    assert (reprint["old_is_reprint"], reprint["new_is_reprint"]) == (False, True)
    assert (reprint["old_reprint_of"], reprint["new_reprint_of"]) == (None, str(failure))
    assert Decimal(reprint["old_price"]) == PAID


async def test_an_edit_that_changes_nothing_logs_nothing(shop: Shop):
    await shop.edit(await shop.usage(shop.member_id))

    assert await logs(shop, LogType.MACHINE_USAGE_EDITED) == []


async def test_a_delete_logs_what_was_deleted(shop: Shop):
    usage = await shop.usage(shop.member_id)

    await shop.delete(usage)

    (log,) = await logs(shop, LogType.MACHINE_USAGE_DELETED)
    assert log["machine_usage_id"] == str(usage)
    assert log["machine_name"] == "Apollo"
    assert log["time_started"] == shop.clock.isoformat()
    assert Decimal(log["usage_cost"]) == PAID
    assert [(line["name"], line["amount"]) for line in log["materials"]] == [("PLA", "50.00000")]


async def test_the_list_has_what_an_edit_needs(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.client.get(f"/usages/{shop.member_id}", headers=shop.headers)

    assert response.status_code == codes.OK, response.text
    (listed,) = response.json()
    assert listed["id"] == str(usage)
    assert listed["machine_id"] == str(shop.machine.id)
    (material,) = listed["materials"]
    assert material["resource_id"] == str(shop.resource_id)
    assert (material["name"], material["units"]) == ("PLA", "g")
    assert Decimal(material["amount"]) == 50


# --- what an edit must not change ----------------------------------------


async def change(shop: Shop, model, row_id: UUID, **columns) -> None:
    row = await shop.session.get(model, row_id)
    for name, value in columns.items():
        setattr(row, name, value)
    await shop.session.commit()


async def forget_material(shop: Shop) -> None:
    """Delete the resource as it used to be, along with its past usage."""
    await shop.session.execute(delete(Resource).where(Resource.id == shop.resource_id))
    await shop.session.commit()
    shop.session.expunge_all()


async def test_a_resource_that_was_charged_for_is_not_deleted(shop: Shop):
    usage = await shop.usage(shop.member_id)
    slot = await shop.session.get(ResourceSlot, shop.slot_id)
    slot.valid_resources = []
    await shop.session.commit()

    response = await shop.client.delete(f"/resources/{shop.resource_id}", headers=shop.headers)
    assert response.status_code == codes.CONFLICT, response.text
    assert "Past usages" in response.json()["detail"]

    await shop.delete(usage)
    response = await shop.client.delete(f"/resources/{shop.resource_id}", headers=shop.headers)
    assert response.status_code == codes.OK, response.text


@pytest.mark.parametrize(
    "duration, cost, rate",
    [(60, PAID, None), (60, PAID, Decimal(60)), (0, Decimal("2.50"), None)],
)
async def test_lost_material_is_not_charged_as_time(shop: Shop, duration, cost, rate):
    usage = await shop.usage(shop.member_id)
    await change(shop, MachineUsage, usage, duration_seconds=duration, cost=cost, hourly_rate=rate)
    await forget_material(shop)

    response = await shop.edit(usage, duration=120, resource_usages={})

    assert response.status_code == codes.CONFLICT, response.text
    assert await shop.stored(usage) == (cost, duration, False, None)


async def test_a_free_reprint_with_lost_material_stays_free_or_is_refused(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)
    await forget_material(shop)

    kept = await shop.edit(reprint, duration=120, is_reprint=True, resource_usages={})
    assert kept.status_code == codes.OK, kept.text
    unticked = await shop.edit(reprint, duration=120, resource_usages={})

    assert unticked.status_code == codes.CONFLICT, unticked.text
    assert await shop.stored(reprint) == (Decimal(0), 120, True, failure)


@pytest.mark.parametrize("limit", [Decimal(40), None])
async def test_a_free_reprint_outlives_the_limit_it_was_given_under(shop: Shop, limit):
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)
    await change(shop, MachineType, shop.machine.type_id, free_reprint_limit=limit)

    response = await shop.edit(reprint, duration=120, is_reprint=True)

    assert response.json()["free_reprint"] is True
    assert await shop.stored(reprint) == (Decimal(0), 120, True, failure)
    # A different print has to qualify under the limit there is now.
    await shop.edit(reprint, amount=55, duration=120, is_reprint=True)
    assert await shop.stored(reprint) == (Decimal("4.75"), 120, True, None)


async def test_a_reprint_from_before_claims_were_recorded_stays_free(shop: Shop):
    usage = await shop.usage(shop.member_id)
    await change(shop, MachineUsage, usage, is_reprint=True, cost=Decimal(0))

    response = await shop.edit(usage, duration=120, is_reprint=True)
    assert response.json()["free_reprint"] is True
    assert response.json()["reprint_note"] is None
    assert await shop.stored(usage) == (Decimal(0), 120, True, None)

    await shop.edit(usage)
    assert await shop.stored(usage) == (PAID, 60, False, None)


async def book(shop: Shop, **extra):
    """Log a print the way a member does, as the admin."""
    return await shop.client.post(
        f"/use/{shop.machine.id}",
        headers=shop.headers,
        json={
            "resource_usages": {
                str(shop.slot_id): {
                    "resource_id": str(shop.resource_id), "amount": "50", "is_own_material": False,
                }
            },
            "duration_seconds": 60,
            **extra,
        },
    )


async def latest(shop: Shop, user_id: UUID) -> MachineUsage:
    return await shop.session.scalar(
        select(MachineUsage).where(MachineUsage.user_id == user_id)
        .order_by(MachineUsage.time_started.desc()).limit(1)
    )


@pytest.mark.parametrize("free", [False, True])
async def test_a_print_remembers_its_hourly_rate(shop: Shop, free):
    """A minute at 1.00 an hour is 0.02, which would read back as 1.20."""
    if free:
        await shop.usage(shop.admin_id, failed=True)
    await change(shop, MachineType, shop.machine.type_id, cost_per_hour=Decimal(1))
    response = await book(shop, is_reprint=free)
    assert response.json()["free_reprint"] is free, response.text
    usage = await latest(shop, shop.admin_id)
    assert usage.hourly_rate == 1
    await change(shop, MachineType, shop.machine.type_id, cost_per_hour=Decimal(2))

    await shop.edit(usage.id, duration=7200)

    assert (await shop.stored(usage.id)).cost == Decimal("4.50")


async def test_an_hourly_session_remembers_its_rate(shop: Shop):
    await change(shop, MachineType, shop.machine.type_id, cost_per_hour=Decimal(18), manual_hourly=True)
    usage = uuid4()
    response = await shop.client.post(
        f"/use/{shop.machine.id}/hourly/completed", headers=shop.headers,
        json={"usage_id": str(usage), "duration_seconds": 61},
    )
    assert response.status_code == codes.OK, response.text
    charged = (await shop.stored(usage)).cost
    await change(shop, MachineType, shop.machine.type_id, cost_per_hour=Decimal(36))

    # Saving it as it was charges what it was charged, to the cent.
    await shop.edit(usage, duration=61, resource_usages={})
    assert (await shop.stored(usage)).cost == charged
    await shop.edit(usage, duration=3600, resource_usages={})
    assert (await shop.stored(usage)).cost == Decimal(18)


async def test_saving_a_material_session_unchanged_keeps_its_cost(shop: Shop):
    usage = await shop.usage(shop.member_id)
    line = await shop.session.scalar(
        select(ResourceUsageQuantity).where(ResourceUsageQuantity.machine_usage_id == usage)
    )
    line.amount = Decimal("12.345")
    await change(shop, MachineUsage, usage, duration_seconds=0, cost=Decimal("0.62"), hourly_rate=Decimal(0))

    response = await shop.edit(usage, amount="12.345", duration=0)

    assert response.status_code == codes.OK, response.text
    assert (await shop.stored(usage)).cost == Decimal("0.62")
    assert await logs(shop, LogType.MACHINE_USAGE_EDITED) == []


async def test_a_failure_being_claimed_cannot_become_free_meanwhile(shop: Shop):
    """The claim is written but not committed when the edit arrives."""
    await shop.usage(shop.member_id, failed=True)
    failure = await shop.usage(shop.member_id, failed=True)
    await shop.session.execute(
        select(User.id).where(User.id == shop.member_id).with_for_update(key_share=True)
    )
    shop.session.add(MachineUsage(
        machine_id=shop.machine.id, user_id=shop.member_id, duration_seconds=60,
        cost=Decimal(0), is_reprint=True, reprint_of_id=failure,
    ))
    await shop.session.flush()

    edit = asyncio.create_task(shop.edit(failure, is_reprint=True))
    await asyncio.sleep(0.5)
    assert not edit.done()
    await shop.session.commit()

    assert "already given for this print" in (await edit).json()["reprint_note"]
    assert await shop.stored(failure) == (PAID, 60, True, None)


async def test_a_new_reprint_waits_for_an_edit_of_the_members_claims(shop: Shop):
    await shop.usage(shop.admin_id, failed=True)
    await shop.session.execute(
        select(User.id).where(User.id == shop.admin_id).with_for_update(key_share=True)
    )

    booking = asyncio.create_task(book(shop, is_reprint=True))
    await asyncio.sleep(0.5)
    assert not booking.done()
    await shop.session.commit()

    assert (await booking).json()["free_reprint"] is True


async def test_a_failure_cannot_outgrow_the_reprint_it_earned(shop: Shop):
    failure = await shop.usage(shop.member_id, failed=True)
    reprint = await shop.usage(shop.member_id, reprint_of=failure)

    refused = await shop.edit(failure, amount=5)
    assert refused.status_code == codes.CONFLICT, refused.text
    assert await shop.stored(failure) == (PAID, 60, False, None)
    assert (await shop.edit(failure, amount=45)).status_code == codes.OK

    # Following the message works.
    await shop.edit(reprint)
    assert (await shop.edit(failure, amount=5)).status_code == codes.OK


async def test_a_cost_too_large_to_store_is_refused(shop: Shop):
    usage = await shop.usage(shop.member_id)

    response = await shop.edit(usage, amount=5_000_000)

    assert response.status_code == codes.UNPROCESSABLE_ENTITY, response.text
    assert "maximum charge" in response.json()["detail"]
    assert (await shop.stored(usage)).cost == PAID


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
