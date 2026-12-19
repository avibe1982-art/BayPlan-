import csv
import io
import math
import re
from array import array
from collections import defaultdict
from statistics import median

import pymupdf as fitz
import streamlit as st

from bayplan_counts import (
    add_totals,
    summarize_slots,
    summarize_totals,
    work_bay_label,
    work_bay_start,
)
from bayplan_restows import parse_restow_pdf, summarize_restows
from bayplan_pdf import (
    BayplanParseError,
    _axis_labels,
    _assign_cell,
    _containing_cell,
    _grid_cells,
    _plus_centers,
    _red_deck_lines,
    _section_header,
    _tier_axis_labels,
    parse_bayplan,
)

st.set_page_config(page_title='Bayplan Analyzer', page_icon='🚢', layout='wide')
st.markdown('<style>html, body, [class*=\"css\"] {direction: rtl; text-align: right;} .stApp {direction: rtl;} </style>', unsafe_allow_html=True)
st.title('מנתח Bayplan')
st.caption("העלאת Bayplan PDF וספירת מכולות ותנועות לפי קבוצת Bay")
st.warning(
    "החישוב מבוסס על זיהוי סימונים וקווי רשת ב‑PDF. יש לאמת את הדוח מול התוכנית "
    "לפני שימוש תפעולי."
)

uploaded = st.file_uploader('העלה קובץ Bayplan בפורמט PDF', type=['pdf'])
second_uploaded = st.file_uploader(
    "קובץ Bayplan נוסף לפריקה או לטעינה (לא חובה)", type=["pdf"]
)
restow_uploaded = st.file_uploader(
    "קובץ Restow list (לא חובה)", type=["pdf"]
)


def detect_type(text):
    normalized = text.upper()
    if re.search(r"\bPOD\s*=", normalized):
        return "פריקה"
    if re.search(r"\bPOL\s*=", normalized):
        return "טעינה"
    return "לא זוהה"


def report_rows(grouped, restows=None):
    restows = restows or {}
    rows = []
    for bay, decks in grouped.items():
        for deck, label in (
            ("on_deck", "מעל הסיפון"),
            ("under_deck", "מתחת לסיפון"),
        ):
            values = decks[deck]
            rows.append(
                {
                    "Bay": bay,
                    "מיקום": label,
                    "מכולות": values["containers"],
                    "תנועות 20ft": values["moves_20ft"],
                    "תנועות 40ft": values["moves_40ft"],
                    "Twin": values["twin_moves"],
                    "מרפסות": values["balconies"],
                    "סה״כ תנועות": values["moves_20ft"] + values["moves_40ft"],
                    "Restows": restows.get(bay, {}).get("restows", 0),
                    "תנועות Restow": restows.get(bay, {}).get("restow_moves", 0),
                }
            )
        if restows.get(bay, {}).get("restows"):
            rows.append(
                {
                    "Bay": bay,
                    "מיקום": "Restow",
                    "מכולות": restows[bay]["restows"],
                    "תנועות 20ft": restows[bay]["restow_moves_20ft"],
                    "תנועות 40ft": restows[bay]["restow_moves_40ft"],
                    "Twin": restows[bay]["restow_twins"],
                    "מרפסות": 0,
                    "סה״כ תנועות": restows[bay]["restow_moves"],
                    "Restows": restows[bay]["restows"],
                    "תנועות Restow": restows[bay]["restow_moves"],
                }
            )
    return rows


def report_csv(grouped, totals, restows=None):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Bay",
            "Deck",
            "Containers",
            "20ft moves",
            "40ft moves",
            "Twin moves",
            "Balconies",
            "Total moves",
            "Restows",
            "Restow moves",
        ]
    )
    for row in report_rows(grouped, restows):
        writer.writerow(
            [
                row["Bay"],
                row["מיקום"],
                row["מכולות"],
                row["תנועות 20ft"],
                row["תנועות 40ft"],
                row["Twin"],
                row["מרפסות"],
                row["סה״כ תנועות"],
                row["Restows"],
                row["תנועות Restow"],
            ]
        )
    writer.writerow([])
    writer.writerow(
        [
            "TOTAL",
            "",
            totals["containers"],
            totals["moves_20ft"],
            totals["moves_40ft"],
            totals["twin_moves"],
            totals["balconies"],
            totals["total_moves"],
            sum(values["restows"] for values in (restows or {}).values()),
            sum(values["restow_moves"] for values in (restows or {}).values()),
        ]
    )
    return "\ufeff" + output.getvalue()


def _group_deck_totals(decks):
    return add_totals(decks["on_deck"], decks["under_deck"])


def _annotation_occupancy(page):
    pixmap = page.get_pixmap(
        matrix=fitz.Matrix(1, 1), colorspace=fitz.csGRAY, alpha=False
    )
    width, height = pixmap.width, pixmap.height
    mask = bytearray(width * height)
    for index, value in enumerate(pixmap.samples):
        if value < 248:
            mask[index] = 1

    for x0, y0, x1, y1 in _grid_cells(page):
        left = max(0, math.floor(x0 - pixmap.x))
        right = min(width, math.ceil(x1 - pixmap.x))
        top = max(0, math.floor(y0 - pixmap.y))
        bottom = min(height, math.ceil(y1 - pixmap.y))
        for y in range(top, bottom):
            start = y * width + left
            mask[start : start + right - left] = b"\1" * (right - left)

    stride = width + 1
    integral = array("I", [0]) * (stride * (height + 1))
    for y in range(height):
        row_sum = 0
        current_row = (y + 1) * stride
        previous_row = y * stride
        source_row = y * width
        for x in range(width):
            row_sum += mask[source_row + x]
            integral[current_row + x + 1] = (
                integral[previous_row + x + 1] + row_sum
            )
    return pixmap.x, pixmap.y, width, height, stride, integral


def _find_clear_annotation_rect(
    page,
    occupancy,
    width,
    height,
    x_bounds,
    y_bounds,
    preferred_x,
    preferred_y,
    reserved,
):
    pix_x, pix_y, pix_width, pix_height, stride, integral = occupancy
    x_start = max(0, math.ceil(x_bounds[0]))
    x_end = min(pix_width - width, math.floor(x_bounds[1] - width))
    y_start = max(0, math.ceil(y_bounds[0]))
    y_end = min(pix_height - height, math.floor(y_bounds[1] - height))
    best = None

    for y in range(y_start, y_end + 1, 2):
        y0 = max(0, math.floor(y - pix_y))
        y1 = min(pix_height, math.ceil(y + height - pix_y))
        if y1 - y0 < height:
            continue
        for x in range(x_start, x_end + 1, 2):
            rect = fitz.Rect(x, y, x + width, y + height)
            if any(rect.intersects(existing) for existing in reserved):
                continue
            x0 = max(0, math.floor(x - pix_x))
            x1 = min(pix_width, math.ceil(x + width - pix_x))
            if x1 - x0 < width:
                continue
            occupied = (
                integral[y1 * stride + x1]
                - integral[y0 * stride + x1]
                - integral[y1 * stride + x0]
                + integral[y0 * stride + x0]
            )
            if occupied:
                continue
            score = abs(rect.x0 + width / 2 - preferred_x) + 0.4 * abs(
                rect.y0 - preferred_y
            )
            if best is None or score < best[0]:
                best = (score, rect)
    return best[1] if best else None


def _group_grid_bounds(page, page_groups):
    headers = [header for values in page_groups.values() for header in values]
    words = page.get_text("words")
    labels = {
        (header["bay"], round(header["y"], 1)): _axis_labels(
            words, header, headers
        )
        for header in headers
    }
    bounds = {}
    for cell in _grid_cells(page):
        header = _section_header(cell, headers, labels)
        if header is None:
            continue
        group = work_bay_label(header["bay"])
        if group not in bounds:
            bounds[group] = [cell[0], cell[1], cell[2], cell[3]]
        else:
            bounds[group][0] = min(bounds[group][0], cell[0])
            bounds[group][1] = min(bounds[group][1], cell[1])
            bounds[group][2] = max(bounds[group][2], cell[2])
            bounds[group][3] = max(bounds[group][3], cell[3])
    return bounds


def _empty_slot_label_rect(
    page,
    headers,
    slots,
    group,
    target_bay,
    text_width,
    target_x,
    grid_bounds,
    reserved,
    label_height=7,
):
    page_bays = {header["bay"] for header in headers}
    known_slots = {
        (slot.bay, slot.row, slot.tier, slot.deck): slot
        for slot in slots
        if slot.bay in page_bays
    }
    occupied_slots = {
        key for key, slot in known_slots.items() if slot.marker is not None
    }
    words = page.get_text("words")
    labels = {
        (header["bay"], round(header["y"], 1)): _axis_labels(
            words, header, headers
        )
        for header in headers
    }
    tier_axes = _tier_axis_labels(words)
    deck_lines = _red_deck_lines(page)
    empty_cells = []
    occupied_cells = []
    target_bay_cells = []
    for cell in _grid_cells(page):
        slot = _assign_cell(cell, headers, deck_lines, labels, tier_axes)
        if (
            slot is None
            or slot.bay != target_bay
            or work_bay_label(slot.bay) != group
        ):
            continue
        target_bay_cells.append(fitz.Rect(*cell))
        key = (slot.bay, slot.row, slot.tier, slot.deck)
        if key in known_slots:
            (empty_cells if key not in occupied_slots else occupied_cells).append(
                fitz.Rect(*cell)
            )

    if not target_bay_cells:
        return None
    left = min(cell.x0 for cell in target_bay_cells)
    right = max(cell.x1 for cell in target_bay_cells)
    _, top, _, bottom = grid_bounds
    label_width = text_width * 0.55 + 2
    pluses = _plus_centers(page)
    candidates = []
    rows = sorted(
        {
            round((cell.y0 + cell.y1) / 2, 1)
            for cell in empty_cells
        }
    )
    for row_y in rows:
        row_cells = [
            cell
            for cell in empty_cells
            if abs((cell.y0 + cell.y1) / 2 - row_y) <= 0.6
        ]
        if not row_cells:
            continue
        row_top = min(cell.y0 for cell in row_cells)
        row_bottom = max(cell.y1 for cell in row_cells)
        if row_bottom - row_top < label_height:
            continue
        y0 = row_top + (row_bottom - row_top - label_height) / 2
        for x0 in range(math.ceil(left + 1), math.floor(right - label_width - 1), 2):
            rect = fitz.Rect(x0, y0, x0 + label_width, y0 + label_height)
            if any(rect.intersects(cell) for cell in occupied_cells):
                continue
            if any(rect.intersects(cell) for cell in reserved):
                continue
            if not any(rect.intersects(cell) for cell in row_cells):
                continue
            if any(fitz.Rect(*word[:4]).intersects(rect) for word in words):
                continue
            if any(rect.contains(fitz.Point(x, y)) for x, y in pluses):
                continue
            scale = min(1, (rect.width - 2) / text_width)
            candidates.append(
                (
                    abs((rect.x0 + rect.x1) / 2 - target_x)
                    + 0.2 * (row_y - top),
                    rect,
                    scale,
                )
            )

    if not candidates:
        return None
    _, rect, scale = min(candidates, key=lambda item: item[0])
    return rect, scale, True


def complete_bay_groups(grouped, headers_by_page):
    for headers in headers_by_page:
        for header in headers:
            group = work_bay_label(header["bay"])
            grouped.setdefault(
                group,
                {
                    "on_deck": add_totals({}, {}),
                    "under_deck": add_totals({}, {}),
                },
            )
    return dict(sorted(grouped.items()))


def _restow_coordinates(entry, position_field, known_bays):
    position = getattr(entry, position_field)
    bay, row, tier = int(position[:2]), int(position[2:4]), int(position[4:6])
    if bay in known_bays:
        bays = {bay}
    elif entry.size_ft == 40 and bay % 2 == 0:
        bays = {neighbor for neighbor in (bay - 1, bay + 1) if neighbor in known_bays}
    else:
        bays = {bay}
    return {(candidate, row, tier) for candidate in bays}


def _restow_cell_marker(entry, slot_key, targets):
    if entry.size_ft == 20:
        return "R"
    bays = {bay for bay, _, _ in targets}
    if len(bays) == 1:
        return "R"
    return "R" if slot_key[0] == min(bays) else "+"


def _count_restow_stack(stack, base_tier, fallback_pitch):
    ordered = sorted(stack, key=lambda item: item[0], reverse=True)
    clusters = []
    for center_y, cell in ordered:
        if not clusters or abs(center_y - clusters[-1][0]) > 1.5:
            clusters.append([center_y, [cell]])
        else:
            clusters[-1][1].append(cell)

    gaps = [
        clusters[index][0] - clusters[index + 1][0]
        for index in range(len(clusters) - 1)
        if 6
        <= clusters[index][0] - clusters[index + 1][0]
        <= fallback_pitch * 1.5
    ]
    pitch = median(gaps) if gaps else fallback_pitch
    mapped = {}
    tier = base_tier
    for index, (center_y, cells) in enumerate(clusters):
        if index:
            gap = clusters[index - 1][0] - center_y
            tier += 2 * max(1, round(gap / pitch))
        for cell in cells:
            mapped[cell] = tier
    return mapped


def _restow_cell_keys(page, headers):
    words = page.get_text("words")
    labels = {
        (header["bay"], round(header["y"], 1)): _axis_labels(
            words, header, headers
        )
        for header in headers
    }
    tier_axes = _tier_axis_labels(words)
    deck_lines = _red_deck_lines(page)
    stacks = defaultdict(list)

    for cell in _grid_cells(page, include_partial_cells=True):
        header = _section_header(cell, headers, labels)
        slot = _assign_cell(cell, headers, deck_lines, labels, tier_axes)
        if header is None or slot is None:
            continue
        on_deck = slot.tier >= 80
        stack_key = (
            slot.bay,
            round(header["y"], 1),
            slot.row,
            "on_deck" if on_deck else "under_deck",
        )
        center_y = (cell[1] + cell[3]) / 2
        stacks[stack_key].append((center_y, slot.tier, cell))

    page_gaps = []
    for stack in stacks.values():
        centers = sorted(
            {round(item[0], 1) for item in stack}, reverse=True
        )
        page_gaps.extend(
            left - right
            for left, right in zip(centers, centers[1:])
            if 6 <= left - right <= 20
        )
    fallback_pitch = median(page_gaps) if page_gaps else 12.0
    cell_keys = {}
    for (bay, _, row, deck), stack in stacks.items():
        bottom_y = max(center_y for center_y, _, _ in stack)
        # Count cell rows from the physical base instead of trusting tier labels.
        base_tier = 82 if deck == "on_deck" else min(
            tier
            for center_y, tier, _ in stack
            if abs(center_y - bottom_y) <= 1.5
        )
        counted = _count_restow_stack(
            [(center_y, cell) for center_y, _, cell in stack],
            base_tier,
            fallback_pitch,
        )
        cell_keys.update(
            {
                cell: (bay, row, tier, deck)
                for cell, tier in counted.items()
            }
        )
    return cell_keys


def annotate_pdf(
    raw, headers_by_page, grouped, totals, operation, slots=None, restows=None
):
    output = fitz.open(stream=raw, filetype="pdf")
    font = fitz.Font("hebo")
    annotation_color = (0.82, 0.04, 0.04)
    restow_color = (0.88, 0.38, 0.05)
    restow_fill = (1.0, 0.74, 0.42)
    restow_positions = restows or []
    position_field = (
        "previous_position" if operation == "פריקה" else "position"
    )
    known_bays = {
        header["bay"]
        for headers in headers_by_page
        for header in headers
    }
    restow_targets = {
        entry: _restow_coordinates(entry, position_field, known_bays)
        for entry in restow_positions
    }
    restow_groups = (
        summarize_restows(restow_positions, position_field, known_bays)
        if restow_positions else {}
    )
    matched_restows = set()
    for page_number, headers in enumerate(headers_by_page):
        page = output[page_number]
        occupancy = _annotation_occupancy(page)
        highlighted = []
        if restow_targets:
            words = page.get_text("words") if operation == "טעינה" else []
            for cell, slot_key in _restow_cell_keys(page, headers).items():
                key = slot_key[:3]
                entries_here = [
                    entry for entry, targets in restow_targets.items()
                    if key in targets
                ]
                if entries_here:
                    codes = [
                        word[4] for word in words
                        if word[4].isalpha()
                        and cell[0] < (word[0] + word[2]) / 2 < cell[2]
                        and cell[1] < (word[1] + word[3]) / 2 < cell[3]
                    ]
                    if codes:
                        positions = ", ".join(sorted(
                            entry.position for entry in entries_here
                        ))
                        raise ValueError(
                            f"מיקום Restow {positions} תואם לתא טעינה "
                            f"עם קוד {', '.join(codes)} ב-Bay {key[0]:02d}; "
                            "יש לבדוק את התוכנית והרשימה."
                        )
                    highlight_rect = fitz.Rect(
                        cell[0] + 0.6, cell[1] + 0.6,
                        cell[2] - 0.6, cell[3] - 0.6,
                    )
                    page.draw_rect(
                        highlight_rect,
                        color=restow_color,
                        fill=restow_fill,
                        fill_opacity=0.35,
                        width=0.8,
                        overlay=True,
                    )
                    highlighted.append(highlight_rect)
                    marker = _restow_cell_marker(
                        entries_here[0], key,
                        restow_targets[entries_here[0]],
                    )
                    marker_size = min(5.5, highlight_rect.height * 0.44)
                    marker_width = font.text_length(marker, fontsize=marker_size)
                    marker_x = (highlight_rect.x0 + highlight_rect.x1 - marker_width) / 2
                    marker_y = (
                        (highlight_rect.y0 + highlight_rect.y1) / 2
                        + marker_size * 0.36
                    )
                    page.insert_text(
                        (marker_x, marker_y),
                        marker,
                        fontname="hebo",
                        fontsize=marker_size,
                        color=restow_color,
                        overlay=True,
                    )
                    matched_restows.update(entries_here)
        reserved = highlighted
        if page_number == 0:
            restow_total = len(restow_positions)
            summary = (
                f"{totals['containers']} CONTAINERS"
                f"  |  {totals['containers_20ft']} 20FT"
                f"  |  {totals['containers_40ft']} 40FT"
                f"  |  {totals['total_moves']} MOVES"
                f"  |  {totals['twin_moves']} TWINS"
                f"  |  {totals['balconies']} BALCONIES"
            )
            if restow_positions:
                summary += f"  |  {restow_total} RESTOWS"
            summary_font_size = 7.5
            summary_width = math.ceil(
                font.text_length(summary, fontsize=summary_font_size) + 36
            )
            summary_height = 18
            rect = _find_clear_annotation_rect(
                page,
                occupancy,
                summary_width,
                summary_height,
                (210, page.rect.width - 105),
                (8, 44),
                page.rect.width * 0.59,
                17,
                reserved,
            )
            if rect is None:
                raise ValueError("אין מרווח פנוי לסיכום הכללי בלי לכסות את התוכנית.")
            reserved.append(rect)
            inserted = page.insert_textbox(
                rect,
                summary,
                fontname="hebo",
                fontsize=summary_font_size,
                align=1,
                color=annotation_color,
            )
            if inserted < 0:
                raise ValueError("לא ניתן להתאים את הסיכום הכללי למרווח הפנוי.")

        page_groups = {}
        for header in headers:
            group = work_bay_label(header["bay"])
            page_groups.setdefault(group, []).append(header)
        grid_bounds = _group_grid_bounds(page, page_groups)
        group_rows = {
            group: sum(header["y"] for header in values) / len(values)
            for group, values in page_groups.items()
        }

        for group in page_groups:
            decks = grouped[group]
            group_total = _group_deck_totals(decks)
            group_restows = restow_groups.get(group, {})
            if group_total["containers"] == 0 and not group_restows.get("restows"):
                continue
            bay_label = "-".join(str(int(bay)) for bay in group.split("-"))
            counts = [
                f"{label}{decks[deck]['containers']}"
                for deck, label in (("under_deck", "U"), ("on_deck", "D"))
                if decks[deck]["containers"]
            ]
            moves = group_total["moves_20ft"] + group_total["moves_40ft"] + group_restows.get("restow_moves", 0)
            twins = group_total["twin_moves"] + group_restows.get("restow_twins", 0)
            restow_count = group_restows.get("restows", 0)
            metrics = []
            if moves:
                metrics.append(f"MOVES {moves}")
            if twins:
                metrics.append(f"TWINS {twins}")
            if restow_count:
                metrics.append(f"R{restow_count}")
            summary_prefix = ", ".join([f"(Bay {bay_label})", *counts, *metrics]) + ", "
            summary_total = f"={group_total['containers'] + group_restows.get('restows', 0)}"
            details = summary_prefix + summary_total
            center_y = group_rows[group]
            row_y = round(center_y, 1)
            bounds = grid_bounds.get(group)
            if bounds is None:
                raise ValueError(
                    f"לא נמצאה מסגרת Bay עבור הסיכום של {group}."
                )
            grid_left, grid_top, grid_right, grid_bottom = bounds
            target_bay = int(group.split("-")[0])
            target_header = next(
                (header for header in headers if header["bay"] == target_bay),
                None,
            )
            group_center_x = (grid_left + grid_right) / 2
            target_bay_x = (
                target_header["x"]
                if target_header is not None
                else group_center_x
            )
            summary_font_size = 5.2
            text_width = font.text_length(details, fontsize=summary_font_size)
            label_width = math.ceil(text_width + 2)
            label_height = math.ceil(summary_font_size * 1.6)
            placement = None
            placement_bands = [(row_y + 2, grid_top - 2)]
            earlier_rows = [
                grid_bounds[other_group][3]
                for other_group, other_row in group_rows.items()
                if other_row < center_y - 1 and other_group in grid_bounds
            ]
            if earlier_rows:
                placement_bands.append(
                    (max(earlier_rows) + 0.5, row_y - 0.5)
                )
            else:
                placement_bands.append((max(45, row_y - 45), row_y - 0.5))
            for band_top, band_bottom in placement_bands:
                if band_bottom - band_top < label_height:
                    continue
                rect = _find_clear_annotation_rect(
                    page,
                    occupancy,
                    label_width,
                    label_height,
                    (
                        max(grid_left + 1, group_center_x - label_width / 2 - 1),
                        min(grid_right - 1, group_center_x + label_width / 2 + 1),
                    ),
                    (band_top, band_bottom),
                    group_center_x,
                    band_bottom - label_height,
                    reserved,
                )
                if rect is None:
                    rect = _find_clear_annotation_rect(
                        page,
                        occupancy,
                        label_width,
                        label_height,
                        (grid_left + 1, grid_right - 1),
                        (band_top, band_bottom),
                        target_bay_x,
                        band_bottom - label_height,
                        reserved,
                    )
                if rect is not None:
                    placement = (
                        rect,
                        min(1, (rect.width - 2) / text_width),
                        False,
                    )
                    break
            if placement is None:
                compact_width = math.ceil(text_width * 0.55 + 2)
                band_top = max(earlier_rows) + 0.5 if earlier_rows else max(45, row_y - 45)
                rect = _find_clear_annotation_rect(
                    page, occupancy, compact_width, 7,
                    (grid_left + 1, grid_right - 1),
                    (band_top, grid_top - 2),
                    target_bay_x, row_y - 3.5, reserved,
                )
                if rect is not None:
                    placement = (rect, min(1, (rect.width - 2) / text_width), False)
            if placement is None and slots is not None:
                placement = _empty_slot_label_rect(
                    page,
                    headers,
                    slots,
                    group,
                    target_bay,
                    text_width,
                    target_bay_x,
                    bounds,
                    reserved,
                )
            wrapped = None
            if placement is None and slots is not None:
                first_line = ", ".join([f"(Bay {bay_label})", *counts]) + ","
                second_prefix = ", ".join(metrics)
                if second_prefix:
                    second_prefix += ", "
                wrapped_width = max(
                    font.text_length(first_line, fontsize=summary_font_size),
                    font.text_length(second_prefix + summary_total, fontsize=summary_font_size),
                )
                placement = _empty_slot_label_rect(
                    page, headers, slots, group, target_bay, wrapped_width,
                    target_bay_x, bounds, reserved, label_height=11,
                )
                if placement is not None:
                    wrapped = (first_line, second_prefix)
            if placement is None:
                raise ValueError(f"אין שטח פנוי להצגת הסיכום של Bay {bay_label}.")
            rect, scale, cover_grid = placement
            if cover_grid:
                page.draw_rect(
                    rect,
                    color=None,
                    fill=(1, 1, 1),
                    overlay=True,
                )
            reserved.append(rect)
            if wrapped is not None:
                first_line, second_prefix = wrapped
                first_width = font.text_length(first_line, fontsize=summary_font_size)
                second_width = font.text_length(second_prefix + summary_total, fontsize=summary_font_size)
                for text, text_width, baseline in (
                    (first_line, first_width, rect.y0 + 4.5),
                    (second_prefix, second_width, rect.y0 + 9.7),
                ):
                    start_x = rect.x0 + (rect.width - text_width * scale) / 2
                    page.insert_text(
                        (start_x, baseline), text, fontname="hebo",
                        fontsize=summary_font_size,
                        morph=(fitz.Point(start_x, baseline), fitz.Matrix(scale, 0, 0, 1, 0, 0)),
                        color=annotation_color,
                    )
                total_x = start_x + font.text_length(second_prefix, fontsize=summary_font_size) * scale
                page.insert_text(
                    (total_x, baseline), summary_total, fontname="hebo",
                    fontsize=summary_font_size,
                    morph=(fitz.Point(total_x, baseline), fitz.Matrix(scale, 0, 0, 1, 0, 0)),
                    color=(0.02, 0.24, 0.72),
                )
                continue
            baseline = (rect.y0 + rect.y1) / 2 + summary_font_size * 0.35
            start_x = rect.x0 + (rect.width - text_width * scale) / 2
            prefix_width = font.text_length(
                summary_prefix, fontsize=summary_font_size
            )
            page.insert_text(
                (start_x, baseline),
                summary_prefix,
                fontname="hebo",
                fontsize=summary_font_size,
                morph=(
                    fitz.Point(start_x, baseline),
                    fitz.Matrix(scale, 0, 0, 1, 0, 0),
                ),
                color=annotation_color,
            )
            total_x = start_x + prefix_width * scale
            page.insert_text(
                (total_x, baseline),
                summary_total,
                fontname="hebo",
                fontsize=summary_font_size,
                morph=(
                    fitz.Point(total_x, baseline),
                    fitz.Matrix(scale, 0, 0, 1, 0, 0),
                ),
                color=(0.02, 0.24, 0.72),
            )
    if restow_targets and matched_restows != set(restow_targets):
        missing = sorted(
            entry.previous_position if position_field == "previous_position"
            else entry.position
            for entry in set(restow_targets) - matched_restows
        )
        raise ValueError(
            f"לא ניתן למפות את כל מיקומי ה־Restow בתוכנית: {', '.join(missing)}."
        )
    if restow_positions:
        for page in output:
            page.insert_text(
                (page.rect.width - 180, page.rect.height - 18),
                "ORANGE: RESTOW POSITION  |  R: RESTOWS",
                fontname="hebo",
                fontsize=6,
                color=restow_color,
            )
    return output.tobytes(garbage=4, deflate=True)


def analyze_upload(upload):
    raw = upload.getvalue()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
        operation = detect_type(text)
        if operation == "לא זוהה":
            raise ValueError("לא זוהה בכותרת הקובץ POD או POL, ולכן סוג הפעולה אינו ברור.")
        slots, headers = parse_bayplan(doc, discharge=operation == "פריקה")
        grouped = complete_bay_groups(summarize_slots(slots), headers)
        return {
            "raw": raw, "pages": len(doc), "operation": operation,
            "slots": slots, "headers": headers, "grouped": grouped,
            "totals": summarize_totals(grouped),
        }


def _green_empty_container_counts(loading):
    raw = loading.get("raw")
    if raw is None:
        return {}

    marker_by_key = {
        (slot.bay, slot.row, slot.tier, slot.deck): slot.marker
        for slot in loading.get("slots", [])
    }
    green_slots = set()
    with fitz.open(stream=raw, filetype="pdf") as document:
        for page, headers in zip(document, loading.get("headers", [])):
            words = page.get_text("words")
            cells = _grid_cells(page, include_column_cells=False)
            deck_lines = _red_deck_lines(page)
            tier_axes = _tier_axis_labels(words)
            labels = {
                (header["bay"], round(header["y"], 1)): _axis_labels(
                    words, header, headers
                )
                for header in headers
            }
            for drawing in page.get_drawings():
                fill = drawing.get("fill")
                if fill is None or len(fill) != 3 or not all(
                    abs(actual - expected) < 0.01
                    for actual, expected in zip(fill, (0.0, 0.39216, 0.0))
                ):
                    continue
                rect = drawing["rect"]
                cell = _containing_cell(
                    cells,
                    (rect.x0 + rect.x1) / 2,
                    (rect.y0 + rect.y1) / 2,
                )
                if cell is None:
                    continue
                slot = _assign_cell(
                    cell, headers, deck_lines, labels, tier_axes
                )
                if slot is not None:
                    green_slots.add((slot.bay, slot.row, slot.tier, slot.deck))

    counts = defaultdict(int)
    for bay, row, tier, deck in green_slots:
        key = (bay, row, tier, deck)
        group_start = work_bay_start(bay)
        if group_start % 2 and marker_by_key.get(key) == "+":
            partner_bay = group_start + 2 if bay == group_start else group_start
            if (partner_bay, row, tier, deck) in green_slots:
                continue
        counts[work_bay_label(bay)] += 1
    return dict(counts)


def combined_rows(discharge, loading):
    if discharge is None and loading is None:
        raise ValueError("יש להעלות קובץ פריקה או טעינה.")
    discharge_groups = discharge["grouped"] if discharge is not None else {}
    loading_groups = loading["grouped"] if loading is not None else {}
    discharge_restows = discharge.get("restows", {}) if discharge is not None else {}
    loading_restows = loading.get("restows", {}) if loading is not None else {}
    empty_loading_by_group = _green_empty_container_counts(loading) if loading is not None else {}
    rows = []
    for group in sorted(
        discharge_groups.keys() | loading_groups.keys()
        | discharge_restows.keys() | loading_restows.keys(),
        key=lambda value: int(value.split("-")[0]),
        reverse=True,
    ):
        left = _group_deck_totals(discharge_groups[group]) if group in discharge_groups else None
        right = _group_deck_totals(loading_groups[group]) if group in loading_groups else None
        left_restow = discharge_restows.get(group, {})
        right_restow = loading_restows.get(group, {})
        discharge_count = left["containers"] if left is not None else None
        loading_count = right["containers"] if right is not None else None
        rows.append({
            "bay": group,
            "discharge": discharge_count,
            "loading": loading_count,
            "restows_discharge": left_restow.get("restows", 0) if discharge is not None else None,
            "restows_loading": right_restow.get("restows", 0) if loading is not None else None,
            "empty_loading": empty_loading_by_group.get(group, 0) if loading is not None else None,
            "containers": (
                (left["containers"] if left is not None else 0)
                + (right["containers"] if right is not None else 0)
                + left_restow.get("restows", 0)
                + right_restow.get("restows", 0)
                if (discharge is None or left is not None)
                and (loading is None or right is not None)
                else None
            ),
            "moves": (
                (left["moves_20ft"] + left["moves_40ft"] if left is not None else 0)
                + (right["moves_20ft"] + right["moves_40ft"] if right is not None else 0)
                + left_restow.get("restow_moves", 0)
                + right_restow.get("restow_moves", 0)
                if (discharge is None or left is not None)
                and (loading is None or right is not None)
                else None
            ),
        })
    return rows


def _bay_start(label):
    return int(label.split("-")[0])


def _bay_center(label):
    start = _bay_start(label)
    return start + 1 if "-" in label else start


def _accommodation_boundaries(bays):
    ordered = sorted(set(bays), key=lambda bay: (_bay_center(bay), _bay_start(bay)))
    return [
        (lower, higher)
        for lower, higher in zip(ordered, ordered[1:])
        if _bay_center(higher) - _bay_center(lower) == 4
    ]


def _maximum_simultaneous_cranes(
    rows, minimum_containers=51, minimum_bay_gap=8, maximum_cranes=8,
    accommodation=None,
):
    def effective_position(row):
        center = _bay_center(row["bay"])
        if accommodation is not None and center >= _bay_center(accommodation[1]):
            return center + 4
        return center

    eligible = sorted(
        (row for row in rows
         if row["containers"] is not None and row["containers"] >= minimum_containers),
        key=effective_position,
    )
    selected = []
    for row in eligible:
        if not selected or effective_position(row) - effective_position(selected[-1]) >= minimum_bay_gap:
            selected.append(row)
            if len(selected) == maximum_cranes:
                break
    return selected


def _top_bay_workloads(rows, value_key, accommodation=None, limit=6):
    by_center = defaultdict(list)
    for row in rows:
        by_center[_bay_center(row["bay"])].append(row)
    if not by_center:
        return []
    first_bay, last_bay = min(by_center), max(by_center)
    boundary = _bay_center(accommodation[0]) if accommodation else None
    pairs = []
    isolated = []
    for row in rows:
        center = _bay_center(row["bay"])
        value = row[value_key]
        if value is None or value <= 0:
            continue
        neighbors = []
        for neighbor_center in (center - 4, center + 4):
            if min(center, neighbor_center) == boundary:
                continue
            adjacent_rows = by_center.get(neighbor_center, [])
            if not adjacent_rows:
                if first_bay <= neighbor_center <= last_bay:
                    neighbors.append(None)
                continue
            for neighbor in adjacent_rows:
                neighbor_value = neighbor[value_key]
                neighbors.append(neighbor_value)
                if neighbor_center > center and neighbor_value is not None and neighbor_value > 0:
                    pairs.append({
                        "bays": f'{row["bay"]} + {neighbor["bay"]}',
                        "value": value + neighbor_value,
                        "start": _bay_start(row["bay"]),
                        "members": (row["bay"], neighbor["bay"]),
                    })
        if all(neighbor == 0 for neighbor in neighbors):
            isolated.append({
                "bays": row["bay"], "value": value, "start": _bay_start(row["bay"]),
            })

    selected_pairs = []
    used_bays = set()
    for pair in sorted(pairs, key=lambda item: (-item["value"], item["start"])):
        if any(bay in used_bays for bay in pair["members"]):
            continue
        selected_pairs.append(pair)
        used_bays.update(pair["members"])

    results = selected_pairs + isolated
    return sorted(
        (
            {key: value for key, value in item.items() if key != "members"}
            for item in results if item["value"] > 50
        ),
        key=lambda item: (-item["value"], item["start"]),
    )[:limit]


def combined_pdf(discharge, loading, accommodation=None):
    rows = combined_rows(discharge, loading)
    if not rows:
        raise ValueError("לא זוהו מחסנים בקבצים.")
    if accommodation is not None and accommodation not in _accommodation_boundaries(
        row["bay"] for row in rows
    ):
        raise ValueError("יש לבחור מיקום בין שני מחסנים סמוכים במפה.")
    crane_bays = _maximum_simultaneous_cranes(rows, accommodation=accommodation)
    top_container_pairs = _top_bay_workloads(rows, "containers", accommodation)
    top_move_pairs = _top_bay_workloads(rows, "moves", accommodation)
    discharge_restows = discharge.get("restows", {}) if discharge is not None else {}
    loading_restows = loading.get("restows", {}) if loading is not None else {}
    total_restows_discharge = sum(
        values["restows"] for values in discharge_restows.values()
    )
    total_restows_loading = sum(
        values["restows"] for values in loading_restows.values()
    )
    total_restow_moves = sum(
        values["restow_moves"]
        for values in (*discharge_restows.values(), *loading_restows.values())
    )
    total_containers = (
        (discharge["totals"]["containers"] if discharge is not None else 0)
        + (loading["totals"]["containers"] if loading is not None else 0)
        + total_restows_discharge + total_restows_loading
    )
    total_moves = (
        (discharge["totals"]["total_moves"] if discharge is not None else 0)
        + (loading["totals"]["total_moves"] if loading is not None else 0)
        + total_restow_moves
    )
    per_page = 18
    navy = (0.08, 0.18, 0.29)
    dark = (0.13, 0.25, 0.35)
    pale = (0.93, 0.96, 0.98)
    teal = (0.08, 0.46, 0.44)
    restow_color = (0.88, 0.38, 0.05)
    restow_fill = (1.0, 0.86, 0.66)

    def hebrew(page, rect, text, size, color="#263f53"):
        remaining, _ = page.insert_htmlbox(
            rect, f'<div dir="rtl">{text}</div>',
            css=f"* {{font-family: sans-serif; font-size: {size}px; color: {color};}}",
        )
        if remaining < 0:
            raise ValueError("לא ניתן להתאים את טקסט הסיכום לעמוד.")

    def centered(page, rect, text, fontsize, color=dark):
        remaining = page.insert_textbox(
            rect, str(text), fontname="hebo", fontsize=fontsize, color=color, align=1,
        )
        if remaining < 0:
            raise ValueError("לא ניתן להתאים את סיכום המחסן לעמוד.")

    with fitz.open() as output:
        for offset in range(0, len(rows), per_page):
            end = len(rows) - offset
            batch = rows[max(0, end - per_page):end]
            page = output.new_page(width=1191, height=842)
            page.draw_rect(page.rect, color=None, fill=(0.96, 0.97, 0.98))
            page.draw_rect(fitz.Rect(0, 0, 1191, 100), color=None, fill=navy)
            single_operation = discharge is None or loading is None
            title = (
                "סיכום טעינה לפי מחסן" if discharge is None
                else "סיכום פריקה לפי מחסן" if loading is None
                else "סיכום פריקה וטעינה לפי מחסן"
            )
            hebrew(page, fitz.Rect(700, 22, 1140, 62), title, 23, "#ffffff")
            hebrew(page, fitz.Rect(735, 58, 1140, 88), "מפת מחסנים סכמטית", 12, "#d5e5ee")
            if offset == 0:
                hebrew(page, fitz.Rect(910, 124, 1140, 154), "סה״כ מכולות כולל עיתוקים", 14)
                centered(page, fitz.Rect(930, 156, 1120, 198), total_containers, 22, teal)
                hebrew(page, fitz.Rect(620, 124, 850, 154), "סה״כ תנועות בקובץ" if single_operation else "סה״כ תנועות משני הקבצים", 14)
                centered(page, fitz.Rect(640, 156, 830, 198), total_moves, 22, teal)
                hebrew(page, fitz.Rect(360, 124, 580, 154), "עיתוקים החוצה", 14)
                centered(page, fitz.Rect(380, 156, 560, 198), total_restows_discharge if discharge is not None else "N/A", 22, teal)
                hebrew(page, fitz.Rect(100, 124, 320, 154), "עיתוקים פנימה", 14)
                centered(page, fitz.Rect(120, 156, 300, 198), total_restows_loading if loading is not None else "N/A", 22, teal)
            centered(page, fitz.Rect(55, 134, 200, 156), f"{offset // per_page + 1} / {math.ceil(len(rows) / per_page)}", 10)

            batch_bays = [row["bay"] for row in batch]
            boundary_index = None
            if accommodation is not None and all(bay in batch_bays for bay in accommodation):
                boundary_index = batch_bays.index(accommodation[1]) + 1
            gap = 18 if boundary_index is not None else 0
            cell_width = 54 if boundary_index is not None else 55
            start_x = 1032 - len(batch) * cell_width - gap
            label_x = 1040
            if accommodation is not None and any(bay in batch_bays for bay in accommodation):
                hebrew(
                    page, fitz.Rect(350, 198, 1028, 220),
                    f"מבנה מגורים בין {accommodation[0]} ל־{accommodation[1]}", 11,
                )
            for label, top in (
                ("מכולות בקובץ" if single_operation else "מכולות ביחד", 220),
                ("תנועות בקובץ" if single_operation else "תנועות ביחד", 254),
                ("מחסן", 288),
                ("פריקה", 322),
                ("טעינה", 356),
                ("עיתוקים החוצה", 390),
                ("עיתוקים פנימה", 424),
                ("מכולות ריקות", 458),
            ):
                hebrew(page, fitz.Rect(label_x, top + 5, 1160, top + 32), label, 13)

            for index, row in enumerate(batch):
                x = start_x + index * cell_width
                if boundary_index is not None and index >= boundary_index:
                    x += gap
                for key, top, fill, color in (
                    ("containers", 220, (0.83, 0.94, 0.91), teal),
                    ("moves", 254, (0.86, 0.91, 0.98), (0.18, 0.32, 0.55)),
                    ("bay", 288, navy, (1, 1, 1)),
                    ("discharge", 322, (1, 1, 1), dark),
                    ("loading", 356, (1, 1, 1), dark),
                    ("restows_discharge", 390, restow_fill, restow_color),
                    ("restows_loading", 424, restow_fill, restow_color),
                    ("empty_loading", 458, (0.83, 0.94, 0.91), (0.0, 0.392, 0.0)),
                ):
                    rect = fitz.Rect(x, top, x + cell_width - 4, top + 34)
                    page.draw_rect(rect, color=None, fill=fill)
                    value = row[key] if row[key] is not None else "N/A"
                    centered(page, fitz.Rect(x, top + 7, x + cell_width - 4, top + 30), value, 11, color)

            if accommodation is not None:
                marker_x = None
                if boundary_index is not None:
                    marker_x = start_x + boundary_index * cell_width + 5
                elif accommodation[0] in batch_bays:
                    marker_x = start_x - 8
                elif accommodation[1] in batch_bays:
                    marker_x = 1032
                if marker_x is not None:
                    page.draw_rect(
                        fitz.Rect(marker_x, 220, marker_x + 6, 492),
                        color=None, fill=navy,
                    )

            ship = page.new_shape()
            ship.draw_polyline([(42, 526), (1032, 526), (954, 562), (74, 562), (42, 526)])
            ship.finish(color=None, fill=(0.14, 0.30, 0.41))
            ship.commit()
            page.draw_rect(fitz.Rect(70, 510, 120, 526), color=None, fill=(0.14, 0.30, 0.41))
            page.draw_rect(fitz.Rect(82, 496, 108, 510), color=None, fill=(0.14, 0.30, 0.41))
            if offset != 0:
                continue

            page.draw_rect(
                fitz.Rect(42, 666, 1149, 704), color=None, fill=pale,
            )
            hebrew(
                page, fitz.Rect(55, 670, 1135, 697),
                f"כמות מקסימלית של מנופים: <b>{len(crane_bays)}</b>",
                14,
            )

            for title, pairs, x0, x1, row_fill, title_color in (
                ("עד 6 מחסנים או צמדים עם הכי הרבה מכולות", top_container_pairs,
                 155, 475, (0.83, 0.94, 0.91), "#147671"),
                ("עד 6 מחסנים או צמדים עם הכי הרבה תנועות", top_move_pairs,
                 715, 1035, (0.86, 0.91, 0.98), "#2e528c"),
            ):
                hebrew(
                    page, fitz.Rect(x0 + 8, 707, x1 - 8, 731),
                    title, 13, title_color,
                )
                for index, pair in enumerate(pairs):
                    top = 733 + index * 17
                    rect = fitz.Rect(x0, top, x1, top + 16)
                    page.draw_rect(
                        rect, color=None,
                        fill=(1, 1, 1) if index % 2 == 0 else row_fill,
                    )
                    centered(
                        page, fitz.Rect(x0 + 5, top, x1 - 5, top + 16),
                        f'{pair["bays"]} : {pair["value"]}', 9, dark,
                    )
        return output.tobytes(garbage=4, deflate=True)


restow_entries = []
restow_valid = True
if restow_uploaded is not None:
    try:
        restow_entries = parse_restow_pdf(restow_uploaded.getvalue())
        st.success(f"רשימת Restow נטענה · {len(restow_entries)} מכולות")
    except (fitz.FileDataError, ValueError) as error:
        restow_valid = False
        st.error(f"לא ניתן לקרוא את רשימת ה־Restow: {error}")

analyses = []
for index, upload in enumerate((uploaded, second_uploaded)):
    if upload is None or not restow_valid:
        continue
    with st.container():
        st.subheader(f"קובץ {index + 1}: {upload.name}")
        try:
            analysis = analyze_upload(upload)
            operation = analysis["operation"]
            grouped = analysis["grouped"]
            restow_position = (
                "previous_position" if operation == "פריקה" else "position"
            )
            known_bays = {
                header["bay"]
                for headers in analysis["headers"]
                for header in headers
            }
            restow_groups = (
                summarize_restows(restow_entries, restow_position, known_bays)
                if restow_entries else {}
            )
            analysis["restows"] = restow_groups
            totals = analysis["totals"].copy()
            totals["containers"] += sum(
                values["restows"] for values in restow_groups.values()
            )
            totals["containers_20ft"] += sum(
                values["restows_20ft"] for values in restow_groups.values()
            )
            totals["containers_40ft"] += sum(
                values["restows_40ft"] for values in restow_groups.values()
            )
            totals["moves_20ft"] += sum(
                values["restow_moves_20ft"] for values in restow_groups.values()
            )
            totals["moves_40ft"] += sum(
                values["restow_moves_40ft"] for values in restow_groups.values()
            )
            totals["twin_moves"] += sum(
                values["restow_twins"] for values in restow_groups.values()
            )
            totals["total_moves"] = totals["moves_20ft"] + totals["moves_40ft"]
            st.success(f"קובץ נטען · {analysis['pages']} עמודים · סוג פעולה: {operation}")
            summary_columns = st.columns(3)
            summary_columns[0].metric("מכולות", totals["containers"])
            summary_columns[1].metric("תנועות מנוף", totals["total_moves"])
            summary_columns[2].metric("Twin", totals["twin_moves"])

            container_columns = st.columns(2)
            container_columns[0].metric("מכולות 20ft", totals["containers_20ft"])
            container_columns[1].metric("מכולות 40ft", totals["containers_40ft"])

            extra_columns = st.columns(3)
            extra_columns[0].metric("תנועות 20ft", totals["moves_20ft"])
            extra_columns[1].metric("תנועות 40ft", totals["moves_40ft"])
            extra_columns[2].metric("מרפסות", totals["balconies"])

            pdf_bytes = annotate_pdf(
                analysis["raw"], analysis["headers"], grouped, totals, operation,
                slots=analysis["slots"], restows=restow_entries,
            )
            csv_bytes = report_csv(grouped, totals, restow_groups).encode("utf-8")
            download_columns = st.columns(2)
            download_columns[0].download_button(
                "הורד Bayplan מסומן",
                pdf_bytes,
                file_name=f"bayplan_report_{index + 1}.pdf",
                mime="application/pdf",
                key=f"pdf_{index}",
            )
            download_columns[1].download_button(
                "הורד טבלת CSV",
                csv_bytes,
                file_name=f"bayplan_summary_{index + 1}.csv",
                mime="text/csv",
                key=f"csv_{index}",
            )
            analyses.append(analysis)
        except (fitz.FileDataError, BayplanParseError, ValueError) as error:
            st.error(f"לא ניתן להפיק דוח מהקובץ: {error}")

upload_count = sum(upload is not None for upload in (uploaded, second_uploaded))
if analyses and len(analyses) == upload_count:
    by_operation = {item["operation"]: item for item in analyses}
    if len(by_operation) != len(analyses):
        st.error("לקובץ המשולב יש להעלות קובץ פריקה אחד וקובץ טעינה אחד.")
    else:
        if len(analyses) == 2:
            st.warning(
                "יש לוודא ששני הקבצים שייכים לאותה אונייה והפלגה; "
                "ההתאמה אינה נבדקת אוטומטית."
            )
        st.caption(
            "מפת המחסנים מבוססת על הקבצים שהועלו. "
            "N/A מציין שקובץ לא הועלה או שהמחסן לא זוהה בו, ולא בהכרח שאין בו תנועות."
        )
        try:
            bays = {
                bay
                for analysis in analyses
                for bay in analysis["grouped"].keys() | analysis.get("restows", {}).keys()
            }
            boundaries = _accommodation_boundaries(bays)
            accommodation = st.selectbox(
                "מבנה מגורים בין מחסנים (בחירה ידנית, לא חובה)",
                [None, *boundaries],
                format_func=lambda value: (
                    "לא הוגדר" if value is None else f"בין {value[0]} ל־{value[1]}"
                ),
            )
            st.caption(
                "המיקום אינו מזוהה אוטומטית. כשלא בוחרים מיקום, "
                "החישוב אינו מתחשב במבנה מגורים. יש לאמת את מרווח העבודה בפועל."
            )
            result = combined_pdf(
                by_operation.get("פריקה"), by_operation.get("טעינה"), accommodation
            )
            st.download_button(
                "הורד PDF משולב: מפת מחסנים" if len(analyses) == 2 else "הורד PDF: מפת מחסנים",
                result, file_name="bayplan_combined_map.pdf",
                mime="application/pdf",
            )
        except (fitz.FileDataError, BayplanParseError, ValueError) as error:
            st.error(f"לא ניתן להפיק את הדוח המשולב: {error}")
elif not uploaded and not second_uploaded:
    st.write("לאחר העלאת הקובץ יוצגו סיכום כללי ופירוט לפי קבוצת Bay.")

st.divider()
st.caption(
    "הקובץ המקורי נשמר ללא שינוי. ה‑PDF להורדה כולל סיכום כללי ופירוט לכל קבוצת "
    "Bay באדום, במרווחים פנויים בלבד."
)
