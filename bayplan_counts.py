from collections import defaultdict
from dataclasses import dataclass
from typing import Literal


Deck = Literal["on_deck", "under_deck"]


@dataclass(frozen=True)
class BaySlot:
    bay: int
    row: int
    tier: int
    deck: Deck
    marker: str | None = None


def work_bay_start(bay_number: int) -> int:
    if bay_number < 1:
        raise ValueError("Bay number must be positive")
    if bay_number % 2 == 0:
        return bay_number

    return ((bay_number - 1) // 4) * 4 + 1


def work_bay_label(bay_number: int) -> str:
    first_bay = work_bay_start(bay_number)
    if first_bay % 2 == 0:
        return f"{first_bay:02d}"
    return f"{first_bay:02d}-{first_bay + 2:02d}"


def _empty_totals() -> dict[str, int]:
    return {
        "containers": 0,
        "containers_20ft": 0,
        "containers_40ft": 0,
        "moves_20ft": 0,
        "moves_40ft": 0,
        "twin_moves": 0,
        "balconies": 0,
    }


def summarize_slots(slots: list[BaySlot]) -> dict[str, dict[Deck, dict[str, int]]]:
    positions: dict[tuple[int, int, int, Deck], BaySlot] = {}
    groups: set[str] = set()
    normalized_slots = [
        BaySlot(
            bay=slot.bay,
            row=slot.row,
            tier=slot.tier,
            deck="on_deck" if slot.bay % 2 == 0 else slot.deck,
            marker=slot.marker,
        )
        for slot in slots
    ]

    for slot in normalized_slots:
        key = (slot.bay, slot.row, slot.tier, slot.deck)
        if key in positions:
            raise ValueError(f"Duplicate slot position: {key}")
        positions[key] = slot
        groups.add(work_bay_label(slot.bay))

    grouped: dict[str, dict[Deck, dict[str, int]]] = {
        group: {
            "on_deck": _empty_totals(),
            "under_deck": _empty_totals(),
        }
        for group in sorted(groups)
    }

    pairs = {
        (slot.row, slot.tier, slot.deck, work_bay_start(slot.bay))
        for slot in normalized_slots
    }
    for row, tier, deck, group_start in pairs:
        left = positions.get((group_start, row, tier, deck))
        right = positions.get((group_start + 2, row, tier, deck))
        left_code = bool(left and left.marker and left.marker.isalpha())
        right_code = bool(right and right.marker and right.marker.isalpha())
        left_three_letter_code = bool(
            left and left.marker and len(left.marker) == 3 and left.marker.isalpha()
        )
        right_three_letter_code = bool(
            right and right.marker and len(right.marker) == 3 and right.marker.isalpha()
        )
        left_plus = bool(left and left.marker == "+")
        right_plus = bool(right and right.marker == "+")
        totals = grouped[work_bay_label(group_start)][deck]

        if group_start % 2 == 0:
            slot = left
            if slot and slot.marker and slot.marker.isalpha():
                totals["containers"] += 1
                totals["containers_40ft"] += 1
                totals["moves_40ft"] += 1
            continue

        if left_code and right_code:
            totals["containers"] += 2
            totals["containers_20ft"] += 2
            totals["moves_20ft"] += 1
            totals["twin_moves"] += 1
        elif (left_code and right_plus) or (right_code and left_plus):
            totals["containers"] += 1
            totals["containers_40ft"] += 1
            totals["moves_40ft"] += 1
        elif left_code or right_code:
            totals["containers"] += 1
            totals["containers_20ft"] += 1
            totals["moves_20ft"] += 1
            if (left_three_letter_code and right is None) or (
                right_three_letter_code and left is None
            ):
                totals["balconies"] += 1

    return grouped


def add_totals(
    left: dict[str, int],
    right: dict[str, int],
) -> dict[str, int]:
    totals = _empty_totals()
    for name in totals:
        totals[name] = left.get(name, 0) + right.get(name, 0)
    return totals


def summarize_totals(
    grouped: dict[str, dict[Deck, dict[str, int]]],
) -> dict[str, int]:
    totals = _empty_totals()
    for decks in grouped.values():
        for deck_totals in decks.values():
            for name, count in deck_totals.items():
                totals[name] += count
    totals["total_moves"] = totals["moves_20ft"] + totals["moves_40ft"]
    return totals
