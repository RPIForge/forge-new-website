from collections import Counter
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException

from models.machine_usage import MachineUsage
from models.resource_slot import ResourceSlot
from models.resource_usage_quantity import ResourceUsageQuantity
from schemas.requests import ResourceUsage

# machine_usages.cost holds five digits before the point.
MAX_COST = 100_000


def price_resources(
    slots: list[ResourceSlot],
    resources: dict[UUID, ResourceUsage],
    recorded: list[ResourceUsageQuantity] | None = None,
) -> tuple[list[ResourceUsageQuantity], Decimal]:
    """The materials used and what they come to.

    recorded is what a usage being edited already holds. The machine's slots
    may have changed since, so those materials are accepted as they are,
    whatever slot they are sent under, and keep the price they were charged
    at. Anything new has to fit the slots there are now.
    """
    kept = {line.resource_id: line for line in recorded or []}
    slots_by_id = {slot.id: slot for slot in slots}

    submitted = Counter(usage.resource_id for usage in resources.values())
    keeps_everything = recorded is not None and submitted >= Counter(
        line.resource_id for line in recorded
    )
    if not keeps_everything and not {slot.id for slot in slots if not slot.allow_empty} <= resources.keys():
        raise HTTPException(400, "One or more required resource slots not populated")
    if not {
        slot_id for slot_id, usage in resources.items() if usage.resource_id not in kept
    } <= slots_by_id.keys():
        raise HTTPException(400, "One or more provided resource slots not found")

    lines = []
    cost = Decimal(0)
    for slot_id, usage in resources.items():
        slot = slots_by_id.get(slot_id)
        line = kept.get(usage.resource_id)
        if line is not None:
            resource, unit_price = line.resource, line.cpu_at_usage
        else:
            resource = next((item for item in slot.valid_resources if item.id == usage.resource_id), None)
            if resource is None:
                raise HTTPException(400, f"Resource ID {usage.resource_id} not found")
            unit_price = resource.cost
        already_own = line is not None and line.is_own_material
        if usage.is_own_material and not already_own and not (slot and slot.allow_own_material):
            raise HTTPException(400, f"Resource Slot {slot_id} is marked as own material but cannot be")

        lines.append(ResourceUsageQuantity(
            resource=resource, is_own_material=usage.is_own_material,
            amount=usage.amount, cpu_at_usage=unit_price,
        ))
        if not usage.is_own_material:
            cost += usage.amount * unit_price
    return lines, cost


def price_time(cost_per_hour: Decimal, seconds: int) -> Decimal:
    return round(Decimal(seconds / 3600) * cost_per_hour, 2)


def materials_cost(usage: MachineUsage) -> Decimal:
    """What a logged usage's Forge material came to."""
    return sum(
        (line.amount * line.cpu_at_usage for line in usage.resources_used if not line.is_own_material),
        Decimal(0),
    )


def was_free(usage: MachineUsage, cost_per_hour: Decimal) -> bool:
    """Whether a logged usage was given free as a reprint.

    Reprints from before claims were recorded name no failure. They are the
    ones that cost nothing although what they used has a price.
    """
    if usage.reprint_of_id is not None:
        return True
    if not usage.is_reprint or usage.cost != 0:
        return False
    rate = cost_per_hour if usage.hourly_rate is None else usage.hourly_rate
    return materials_cost(usage) + price_time(rate, usage.duration_seconds) > 0


def materials_lost(usage: MachineUsage, cost_per_hour: Decimal) -> bool:
    """Whether a usage was charged for material it no longer has a record of.

    Deleting a resource used to delete it from past usages too. What is left
    of the cost then looks like machine time, and is not.
    """
    if was_free(usage, cost_per_hour):
        # Only Forge material earns a free reprint, so it had some.
        return not usage.resources_used
    if usage.hourly_rate is None and usage.duration_seconds and usage.resources_used:
        # No rate to check against, and what is left may well be time.
        return False
    rate = cost_per_hour if usage.hourly_rate is None else usage.hourly_rate
    time = price_time(rate, usage.duration_seconds)
    # A cent of leeway, since costs are rounded to one.
    return usage.cost - materials_cost(usage) - time > Decimal("0.01")


def reprice_time(usage: MachineUsage, cost_per_hour: Decimal, seconds: int) -> Decimal:
    """What `seconds` comes to on a logged usage, at the rate it was charged.

    Usages from before the rate was stored have it read back from what was
    paid: the cost less the materials. A free reprint paid nothing, which says
    nothing about the rate, so today's is all there is to go on for those.
    """
    if usage.duration_seconds == 0:
        # Billed by material alone.
        return Decimal(0)

    paid = round(usage.cost - materials_cost(usage), 2)
    free = was_free(usage, cost_per_hour)
    if not free and paid >= 0 and seconds == usage.duration_seconds:
        return paid
    if usage.hourly_rate is not None:
        return price_time(usage.hourly_rate, seconds)
    if (
        free
        or paid < 0
        # Same rate as today. Scaling what was paid would also scale the cent
        # it was rounded to.
        or paid == price_time(cost_per_hour, usage.duration_seconds)
    ):
        return price_time(cost_per_hour, seconds)
    return round(paid * seconds / usage.duration_seconds, 2)
