import re
from collections import defaultdict
from statistics import median

from bayplan_counts import BaySlot


class BayplanParseError(ValueError):
    pass


def collect_bay_headers(page):
    words = page.get_text("words")
    headers = []
    for word in words:
        token = word[4].strip()
        if not re.fullmatch(r"\d{2}", token):
            continue
        bay = int(token)
        x0, y0, x1, y1 = word[:4]
        has_pair = any(
            abs(other[1] - y0) < 2.5
            and 0 <= other[0] - x1 < 35
            and re.fullmatch(r"\(\d{2}\)", other[4].strip())
            for other in words
        )
        has_standalone_count = bay % 2 == 0 and any(
            abs((other[1] + other[3]) / 2 - (y0 + y1) / 2) < 3
            and 0 <= other[0] - x1 < 110
            and re.fullmatch(r"\d{1,3}/\d{1,3}", other[4].strip())
            for other in words
        )
        if has_pair or has_standalone_count or bay == 70:
            headers.append(
                {
                    "bay": bay,
                    "x": (x0 + x1) / 2,
                    "y": (y0 + y1) / 2,
                }
            )

    unique = []
    for header in sorted(headers, key=lambda item: (item["y"], item["x"])):
        if not any(
            other["bay"] == header["bay"]
            and abs(other["x"] - header["x"]) < 20
            and abs(other["y"] - header["y"]) < 12
            for other in unique
        ):
            unique.append(header)
    return unique


def _grid_cells(page, include_column_cells=True, include_partial_cells=False):
    horizontal = defaultdict(set)
    vertical = defaultdict(set)
    filled_cells = set()
    column_outlines = set()
    vertical_outlines = []
    minimum_cell_height = 4 if include_partial_cells else 6
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if (
            drawing.get("fill") is not None
            and 6 <= rect.width <= 15
            and minimum_cell_height <= rect.height <= 15
        ):
            filled_cells.add(tuple(round(value, 1) for value in rect))
        for item in drawing["items"]:
            if item[0] == "re":
                outline = item[1]
                if 6 <= outline.width <= 15 and outline.height > 15:
                    column_outlines.add(
                        tuple(round(value, 1) for value in outline)
                    )
            if item[0] != "l":
                continue
            start, end = item[1], item[2]
            dx, dy = end.x - start.x, end.y - start.y
            if abs(dy) < 0.15 and 6 <= abs(dx) <= 15:
                y = round((start.y + end.y) / 2, 1)
                horizontal[y].add(
                    (round(min(start.x, end.x), 1), round(max(start.x, end.x), 1))
                )
            elif abs(dx) < 0.15 and minimum_cell_height <= abs(dy) <= 15:
                y0, y1 = sorted((round(start.y, 1), round(end.y, 1)))
                vertical[(y0, y1)].add(round((start.x + end.x) / 2, 1))
            elif abs(dx) < 0.15 and include_partial_cells and abs(dy) > 15:
                y0, y1 = sorted((round(start.y, 1), round(end.y, 1)))
                vertical_outlines.append(
                    (round((start.x + end.x) / 2, 1), y0, y1)
                )

    def has_horizontal_edge(y, x0, x1):
        return any(
            left <= x0 + 0.25 and right >= x1 - 0.25
            for left, right in horizontal.get(round(y, 1), ())
        )

    for x, top, bottom in vertical_outlines:
        edges = sorted(
            y
            for y, segments in horizontal.items()
            if top - 0.3 <= y <= bottom + 0.3
            and any(left <= x + 0.25 and right >= x - 0.25 for left, right in segments)
        )
        for y0, y1 in zip(edges, edges[1:]):
            if minimum_cell_height <= y1 - y0 <= 15:
                vertical[(y0, y1)].add(x)

    cells = set(filled_cells)
    if include_column_cells:
        typical_height = (
            median(
                cell[3] - cell[1]
                for cell in filled_cells
                if cell[3] - cell[1] >= 6
            )
            if filled_cells
            else None
        )
        for x0, top, x1, bottom in column_outlines:
            edges = sorted(
                y
                for y in horizontal
                if top - 0.3 <= y <= bottom + 0.3
                and has_horizontal_edge(y, x0, x1)
            )
            for y0, y1 in zip(edges, edges[1:]):
                if (
                    minimum_cell_height <= y1 - y0 <= 15
                    and (
                        typical_height is None
                        or y1 - y0 >= typical_height * (
                            0.4 if include_partial_cells else 0.84
                        )
                    )
                ):
                    cells.add((x0, y0, x1, y1))
    for (y0, y1), x_values in vertical.items():
        ordered_x = sorted(x_values)
        for index, x0 in enumerate(ordered_x):
            for x1 in ordered_x[index + 1 :]:
                width = x1 - x0
                if width > 15:
                    break
                if width < 6:
                    continue
                if not minimum_cell_height <= y1 - y0 <= 15:
                    continue
                if has_horizontal_edge(y0, x0, x1) and has_horizontal_edge(
                    y1, x0, x1
                ):
                    cells.add((x0, y0, x1, y1))
    if include_partial_cells:
        filled_by_left = defaultdict(list)
        for outer in filled_cells:
            filled_by_left[round(outer[0])].append(outer)
        cells = {
            cell for cell in cells
            if not any(
                abs(cell[0] - outer[0]) <= 0.3
                and abs(cell[2] - outer[2]) <= 0.3
                and cell[1] >= outer[1] - 0.3
                and cell[3] <= outer[3] + 0.3
                and cell[3] - cell[1] < (outer[3] - outer[1]) * 0.8
                for x in range(round(cell[0]) - 1, round(cell[0]) + 2)
                for outer in filled_by_left[x]
            )
        }
    unique_cells = []
    for cell in sorted(
        cells, key=lambda value: (value[2] - value[0]) * (value[3] - value[1])
    ):
        center_x = (cell[0] + cell[2]) / 2
        center_y = (cell[1] + cell[3]) / 2
        if not any(
            abs(center_x - (other[0] + other[2]) / 2) < 0.6
            and (
                abs(center_y - (other[1] + other[3]) / 2) < 0.6
                or (
                    cell[1] <= other[1] + 0.3
                    and cell[3] >= other[3] - 0.3
                )
            )
            for other in unique_cells
        ):
            unique_cells.append(cell)
    return unique_cells


def _plus_centers(page):
    horizontal = set()
    vertical = set()
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            start, end = item[1], item[2]
            dx, dy = end.x - start.x, end.y - start.y
            if abs(dy) < 0.15 and 2.8 <= abs(dx) <= 6.2:
                horizontal.add(
                    (
                        round((start.y + end.y) / 2, 1),
                        round(min(start.x, end.x), 1),
                        round(max(start.x, end.x), 1),
                    )
                )
            elif abs(dx) < 0.15 and 2.8 <= abs(dy) <= 6.2:
                vertical.add(
                    (
                        round((start.x + end.x) / 2, 1),
                        round(min(start.y, end.y), 1),
                        round(max(start.y, end.y), 1),
                    )
                )

    centers = set()
    for y, x0, x1 in horizontal:
        center_x = (x0 + x1) / 2
        for x, y0, y1 in vertical:
            center_y = (y0 + y1) / 2
            if (
                abs(center_x - x) <= 0.7
                and abs(y - center_y) <= 0.7
                and x0 <= x <= x1
                and y0 <= y <= y1
            ):
                centers.add((round(x, 1), round(y, 1)))
    return centers


def _red_deck_lines(page):
    lines = set()
    for drawing in page.get_drawings():
        fill = drawing.get("fill")
        rect = drawing["rect"]
        if (
            fill
            and fill[0] > 0.4
            and fill[0] < 0.8
            and fill[1] < 0.2
            and rect.width >= 20
            and rect.height <= 3
        ):
            lines.add(round((rect.y0 + rect.y1) / 2, 1))
    return sorted(lines)


def _section_header(cell, headers, labels=None):
    x0, y0, x1, y1 = cell
    center_x = (x0 + x1) / 2
    center_y = (y0 + y1) / 2
    section_rows = sorted({round(header["y"], 1) for header in headers})
    preceding_rows = [row for row in section_rows if row <= center_y]
    if not preceding_rows:
        return None
    row_y = preceding_rows[-1]
    candidates = [
        header for header in headers if abs(header["y"] - row_y) <= 1
    ]
    def center_for(header):
        if labels is not None:
            row_labels = labels.get((header["bay"], round(header["y"], 1)), ())
            if row_labels:
                row_x = [x for x, _ in row_labels]
                return (min(row_x) + max(row_x)) / 2
        return _header_center(header)

    nearest = min(candidates, key=lambda header: abs(center_for(header) - center_x))
    header_x_positions = sorted({center_for(header) for header in candidates})
    spacing = min(
        (
            abs(left - right)
            for index, left in enumerate(header_x_positions)
            for right in header_x_positions[index + 1 :]
        ),
        default=204,
    )
    max_distance = min(102, spacing / 2)
    return nearest if abs(center_for(nearest) - center_x) <= max_distance else None


def _assign_marker(word, headers, deck_lines, labels, tier_axes, marker):
    x = (word[0] + word[2]) / 2
    y = (word[1] + word[3]) / 2
    header = _section_header((x, y, x, y), headers, labels)
    if header is None:
        return None

    rows = labels[header["bay"], round(header["y"], 1)]
    row_candidates = [(abs(x - row_x), row) for row_x, row in rows]
    tier_candidate = _nearest_tier(x, y, tier_axes)
    if not row_candidates or min(row_candidates)[0] > 6:
        return None
    if tier_candidate is None or tier_candidate[0] > 6:
        return None

    divider = min(deck_lines, key=lambda line: abs(line - (header["y"] + 109.5)))
    return BaySlot(
        bay=header["bay"],
        row=min(row_candidates)[1],
        tier=tier_candidate[1],
        deck="on_deck" if y < divider else "under_deck",
        marker=marker,
    )


def _tier_axis_labels(words):
    candidates = defaultdict(list)
    for word in words:
        token = word[4].strip()
        if not re.fullmatch(r"\d{2}", token):
            continue
        value = int(token)
        if not (2 <= value <= 18 or 80 <= value <= 98) or value % 2:
            continue
        x = (word[0] + word[2]) / 2
        y = (word[1] + word[3]) / 2
        candidates[round(x, 1)].append((y, value))
    return sorted(
        (x, round(y, 1), value)
        for x, labels in candidates.items()
        if len({value for _, value in labels}) >= 6
        for y, value in labels
    )


def _nearest_tier(x, y, tier_axes):
    axes = defaultdict(list)
    for axis_x, axis_y, tier in tier_axes:
        axes[axis_x].append((axis_y, tier))
    if not axes:
        return None

    candidates = []
    for axis_x, labels in axes.items():
        distance, tier = min(
            (abs(y - axis_y), tier) for axis_y, tier in labels
        )
        candidates.append((distance, abs(x - axis_x), tier))
    distance, _, tier = min(candidates)
    return distance, tier


def _header_center(header):
    return header["x"] if header["bay"] % 2 == 0 else header["x"] + 16


def _axis_labels(words, header, headers):
    candidates = defaultdict(list)
    row_headers = sorted(
        (
            candidate
            for candidate in headers
            if abs(candidate["y"] - header["y"]) <= 1
        ),
        key=_header_center,
    )
    center_x = _header_center(header)
    index = next(
        i for i, candidate in enumerate(row_headers) if candidate is header
    )
    if len(row_headers) == 1:
        left, right = center_x - 102, center_x + 102
    else:
        left = (
            (center_x + _header_center(row_headers[index - 1])) / 2
            if index > 0
            else center_x - (_header_center(row_headers[1]) - center_x) / 2
        )
        right = (
            (center_x + _header_center(row_headers[index + 1])) / 2
            if index + 1 < len(row_headers)
            else center_x + (center_x - _header_center(row_headers[index - 1])) / 2
        )
    for word in words:
        token = word[4].strip()
        if not token.isdigit():
            continue
        value = int(token)
        x = (word[0] + word[2]) / 2
        y = (word[1] + word[3]) / 2
        if (
            0 <= value <= 16
            and header["y"] + 2 <= y <= header["y"] + 20
            and left <= x <= right
        ):
            candidates[round(y, 1)].append((x, value))
    if not candidates:
        return []

    row_y = max(
        candidates,
        key=lambda y: (
            len({value for _, value in candidates[y]}),
            len(candidates[y]),
            -abs(y - (header["y"] + 8)),
        ),
    )
    if len({value for _, value in candidates[row_y]}) < 6:
        return []
    return candidates[row_y]


def _assign_cell(cell, headers, deck_lines, labels, tier_axes):
    header = _section_header(cell, headers, labels)
    if header is None:
        return None
    x0, y0, x1, y1 = cell
    center_x = (x0 + x1) / 2
    center_y = (y0 + y1) / 2
    rows = labels[header["bay"], round(header["y"], 1)]
    row_candidates = [(abs(center_x - x), row) for x, row in rows]
    tier_candidates = [
        (abs(center_y - axis_y), tier)
        for _, axis_y, tier in tier_axes
    ]
    if not row_candidates or min(row_candidates)[0] > 6:
        return None
    if not tier_candidates or min(tier_candidates)[0] > 6.5:
        return None

    divider = min(deck_lines, key=lambda y: abs(y - (header["y"] + 109.5)))
    return BaySlot(
        bay=header["bay"],
        row=min(row_candidates)[1],
        tier=min(tier_candidates)[1],
        deck="on_deck" if center_y < divider else "under_deck",
    )


def _containing_cell(cells, x, y):
    return next(
        (
            cell
            for cell in cells
            if cell[0] < x < cell[2] and cell[1] < y < cell[3]
        ),
        None,
    )


def _split_merged_markers(word, chars, cells):
    x0, y0, x1, y1 = word[:4]
    word_chars = [
        char for char in chars
        if x0 - 0.1 <= (char["bbox"][0] + char["bbox"][2]) / 2 <= x1 + 0.1
        and y0 - 0.1 <= (char["bbox"][1] + char["bbox"][3]) / 2 <= y1 + 0.1
    ]
    mapped = []
    for char in word_chars:
        left, top, right, bottom = char["bbox"]
        cell = _containing_cell(cells, (left + right) / 2, (top + bottom) / 2)
        mapped.append((cell, char["c"].upper()))
    if len({cell for cell, _ in mapped if cell is not None}) < 2:
        return []
    if "".join(char for _, char in mapped) != word[4].strip().upper():
        raise BayplanParseError("Could not separate overlapping container markers")
    segments = []
    for cell, char in mapped:
        if cell is None:
            raise BayplanParseError("Could not map a character in a container marker")
        if segments and segments[-1][0] == cell:
            segments[-1] = (cell, segments[-1][1] + char)
        else:
            segments.append((cell, char))
    if len({cell for cell, _ in segments}) != len(segments) or any(
        not re.fullmatch(r"[A-Z]{2,5}", token) for _, token in segments
    ):
        raise BayplanParseError("Could not separate container markers into grid cells")
    return [(*cell, token) for cell, token in segments]


def parse_bayplan(doc, discharge=True):
    slots = []
    headers_by_page = []
    unresolved_markers = 0
    unresolved_pluses = 0
    unresolved_cells = 0

    for page in doc:
        words = page.get_text("words")
        headers = collect_bay_headers(page)
        if not headers:
            raise BayplanParseError("No Bay headers were detected on a PDF page")
        cells = _grid_cells(page, include_column_cells=False)
        pluses = _plus_centers(page)
        deck_lines = _red_deck_lines(page)
        if not cells or not deck_lines:
            raise BayplanParseError("The PDF page is missing recognizable Bay grid lines")

        headers_by_page.append(headers)
        tier_axes = _tier_axis_labels(words)
        labels = {
            (header["bay"], round(header["y"], 1)): _axis_labels(
                words, header, headers
            )
            for header in headers
        }

        page_slots = {}
        assigned_cells = {}
        for cell in cells:
            slot = _assign_cell(cell, headers, deck_lines, labels, tier_axes)
            if slot is None:
                if _section_header(cell, headers, labels) is not None:
                    unresolved_cells += 1
                continue
            key = (slot.bay, slot.row, slot.tier, slot.deck)
            if key in page_slots:
                raise BayplanParseError(f"Multiple grid cells map to slot {key}")
            page_slots[key] = slot
            assigned_cells[cell] = key

        marker_words = []
        chars = None
        for word in words:
            token = word[4].strip().upper()
            if re.fullmatch(r"[A-Z]{6,}", token):
                if chars is None:
                    chars = [
                        char
                        for block in page.get_text("rawdict")["blocks"]
                        for line in block.get("lines", [])
                        for span in line["spans"]
                        for char in span["chars"]
                    ]
                marker_words.extend(_split_merged_markers(word, chars, cells))
            else:
                marker_words.append(word)

        for word in marker_words:
            token = word[4].strip().upper()
            if not re.fullmatch(r"[A-Z]{2,5}", token):
                continue
            if discharge and token != "HBT":
                continue
            marker_x = (word[0] + word[2]) / 2
            marker_y = (word[1] + word[3]) / 2
            cell = _containing_cell(cells, marker_x, marker_y)
            if not discharge and cell is None:
                continue
            slot_key = assigned_cells.get(cell)
            if slot_key is None:
                slot = _assign_marker(
                    word, headers, deck_lines, labels, tier_axes, token
                )
                if slot is None:
                    if _section_header(
                        (marker_x, marker_y, marker_x, marker_y), headers, labels
                    ):
                        unresolved_markers += 1
                    continue
                slot_key = (slot.bay, slot.row, slot.tier, slot.deck)
            current = page_slots.get(slot_key)
            if current is None:
                page_slots[slot_key] = BaySlot(
                    bay=slot_key[0],
                    row=slot_key[1],
                    tier=slot_key[2],
                    deck=slot_key[3],
                    marker=token,
                )
            elif current.marker is None:
                page_slots[slot_key] = BaySlot(
                    bay=current.bay,
                    row=current.row,
                    tier=current.tier,
                    deck=current.deck,
                    marker=token,
                )
            else:
                unresolved_markers += 1

        for x, y in pluses:
            cell = _containing_cell(cells, x, y)
            slot_key = assigned_cells.get(cell)
            if slot_key is None:
                slot = _assign_marker(
                    (x, y, x, y, "+"),
                    headers,
                    deck_lines,
                    labels,
                    tier_axes,
                    "+",
                )
                if slot is None:
                    unresolved_pluses += 1
                    continue
                slot_key = (slot.bay, slot.row, slot.tier, slot.deck)
            current = page_slots.get(slot_key)
            if current is None or current.marker is None:
                page_slots[slot_key] = BaySlot(
                    bay=slot_key[0],
                    row=slot_key[1],
                    tier=slot_key[2],
                    deck=slot_key[3],
                    marker="+",
                )
            else:
                unresolved_pluses += 1

        for cell in _grid_cells(page):
            slot = _assign_cell(cell, headers, deck_lines, labels, tier_axes)
            if slot is not None:
                key = (slot.bay, slot.row, slot.tier, slot.deck)
                page_slots.setdefault(key, slot)

        slots.extend(page_slots.values())

    if unresolved_markers or unresolved_pluses or unresolved_cells:
        raise BayplanParseError(
            "Could not map all Bayplan geometry: "
            f"{unresolved_markers} text markers, {unresolved_pluses} plus marks, "
            f"and {unresolved_cells} grid cells"
        )
    return slots, headers_by_page
