import re
from collections import defaultdict
from dataclasses import dataclass

import pymupdf

from bayplan_counts import work_bay_label, work_bay_start


@dataclass(frozen=True)
class Restow:
    previous_position: str
    position: str
    size_ft: int


def parse_restow_pdf(raw: bytes) -> list[Restow]:
    entries = []
    seen_positions = (set(), set())
    found_list = False
    record_pattern = re.compile(
        r"^\s*(\d{6})\s+(\d{6})\s+\S+\s+\S+\s+[A-Z]{4}\d{7}\s+([A-Z0-9]{4})\b"
    )
    with pymupdf.open(stream=raw, filetype="pdf") as document:
        for page in document:
            text = page.get_text(sort=True)
            if "restow list" not in text.lower():
                continue
            found_list = True
            for line in text.splitlines():
                match = record_pattern.match(line)
                if not match:
                    continue
                previous, position, container_type = match.groups()
                if container_type.startswith("22"):
                    size_ft = 20
                elif container_type.startswith("45"):
                    size_ft = 40
                else:
                    raise ValueError(
                        f"סוג מכולה לא נתמך ברשימת Restow: {container_type}."
                    )
                if previous in seen_positions[0] or position in seen_positions[1]:
                    raise ValueError("נמצא מיקום Restow כפול בקובץ.")
                seen_positions[0].add(previous)
                seen_positions[1].add(position)
                entries.append(Restow(previous, position, size_ft))

    if not found_list or not entries:
        raise ValueError("לא נמצאה רשימת Restow תקינה בקובץ.")
    return entries


def _position_parts(position: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"\d{6}", position):
        raise ValueError(f"מיקום Restow לא תקין: {position}.")
    return int(position[:2]), int(position[2:4]), int(position[4:6])


def summarize_restows(
    entries: list[Restow], position_name: str, known_bays: set[int] | None = None
) -> dict[str, dict[str, int]]:
    if position_name not in {"previous_position", "position"}:
        raise ValueError(f"Unknown Restow position field: {position_name}")

    grouped = defaultdict(
        lambda: {
            "restows": 0,
            "restows_20ft": 0,
            "restows_40ft": 0,
            "restow_moves": 0,
            "restow_moves_20ft": 0,
            "restow_moves_40ft": 0,
            "restow_twins": 0,
        }
    )
    twenty_foot_positions = defaultdict(set)
    for entry in entries:
        bay, row, tier = _position_parts(getattr(entry, position_name))
        group = work_bay_label(bay)
        if known_bays is not None and entry.size_ft == 40 and bay % 2 == 0 and bay not in known_bays:
            neighbor_groups = {
                work_bay_label(neighbor)
                for neighbor in (bay - 1, bay + 1)
                if neighbor in known_bays
            }
            if len(neighbor_groups) > 1:
                raise ValueError(f"מיקום Restow {getattr(entry, position_name)} מתאים למספר מחסנים.")
            if neighbor_groups:
                group = neighbor_groups.pop()
        grouped[group]["restows"] += 1
        if entry.size_ft == 40:
            grouped[group]["restows_40ft"] += 1
            grouped[group]["restow_moves_40ft"] += 1
        else:
            grouped[group]["restows_20ft"] += 1
            twenty_foot_positions[(group, row, tier)].add(bay)

    for (group, row, tier), bays in twenty_foot_positions.items():
        group_start = work_bay_start(min(bays))
        twin_pair = (
            group_start % 2 == 1
            and group_start in bays
            and group_start + 2 in bays
        )
        grouped[group]["restow_moves_20ft"] += len(bays) - int(twin_pair)
        grouped[group]["restow_twins"] += int(twin_pair)

    for values in grouped.values():
        values["restow_moves"] = (
            values["restow_moves_20ft"] + values["restow_moves_40ft"]
        )
    return dict(grouped)
