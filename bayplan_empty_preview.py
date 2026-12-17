from collections import Counter

from bayplan_counts import work_bay_label, work_bay_start
from bayplan_pdf import (
    _assign_cell,
    _axis_labels,
    _containing_cell,
    _grid_cells,
    _red_deck_lines,
    _section_header,
    _tier_axis_labels,
)


def count_green_containers(slots, green_positions):
    positions = {
        (slot.bay, slot.row, slot.tier, slot.deck): slot
        for slot in slots
    }
    counts = Counter()
    for key, slot in positions.items():
        if not slot.marker or not slot.marker.isalpha():
            continue
        marked_green = key in green_positions
        if slot.bay % 2:
            first = work_bay_start(slot.bay)
            partner_bay = first + 2 if slot.bay == first else first
            partner_key = (partner_bay, slot.row, slot.tier, slot.deck)
            partner = positions.get(partner_key)
            if partner is not None and partner.marker == "+":
                marked_green = marked_green or partner_key in green_positions
        if marked_green:
            counts[work_bay_label(slot.bay)] += 1
    return counts


def count_empty_containers(doc, headers_by_page, slots):
    green_positions = set()
    for page, headers in zip(doc, headers_by_page):
        words = page.get_text("words")
        cells = _grid_cells(page)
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
            rect = drawing["rect"]
            if (
                fill is None
                or len(fill) != 3
                or fill[1] < 0.2
                or fill[1] <= fill[0] + 0.1
                or fill[1] <= fill[2] + 0.1
                or not (6 <= rect.width <= 15 and 6 <= rect.height <= 15)
            ):
                continue
            x = (rect.x0 + rect.x1) / 2
            y = (rect.y0 + rect.y1) / 2
            cell = _containing_cell(cells, x, y)
            if cell is None:
                continue
            slot = _assign_cell(cell, headers, deck_lines, labels, tier_axes)
            if slot is None:
                if _section_header(cell, headers, labels) is not None:
                    raise ValueError("לא ניתן למפות משבצת ירוקה ל־Bay בקובץ.")
                continue
            green_positions.add((slot.bay, slot.row, slot.tier, slot.deck))
    return count_green_containers(slots, green_positions)
