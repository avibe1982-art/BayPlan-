import csv
import io
import math
import re
from array import array

import pymupdf as fitz
import streamlit as st

from bayplan_counts import add_totals, summarize_slots, summarize_totals, work_bay_label
from bayplan_pdf import (
    BayplanParseError,
    _axis_labels,
    _grid_cells,
    _section_header,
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


def detect_type(text):
    normalized = text.upper()
    if re.search(r"\bPOD\s*=", normalized):
        return "פריקה"
    if re.search(r"\bPOL\s*=", normalized):
        return "טעינה"
    return "לא זוהה"


def report_rows(grouped):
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
                }
            )
    return rows


def report_csv(grouped, totals):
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
        ]
    )
    for row in report_rows(grouped):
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


def _group_annotation_bands(page, page_groups):
    centers = {
        group: sum(
            header["x"] + (16 if header["bay"] % 2 else 0)
            for header in headers
        )
        / len(headers)
        for group, headers in page_groups.items()
    }
    bands = {}
    for group, headers in page_groups.items():
        row_y = sum(header["y"] for header in headers) / len(headers)
        row_groups = sorted(
            (
                (other_group, center)
                for other_group, center in centers.items()
                if abs(
                    sum(header["y"] for header in page_groups[other_group])
                    / len(page_groups[other_group])
                    - row_y
                )
                <= 1
            ),
            key=lambda item: item[1],
        )
        index = next(
            i for i, (other_group, _) in enumerate(row_groups)
            if other_group == group
        )
        center = centers[group]
        if len(row_groups) == 1:
            left, right = 0, page.rect.width
        else:
            left = (
                (center + row_groups[index - 1][1]) / 2
                if index
                else center - (row_groups[1][1] - center) / 2
            )
            right = (
                (center + row_groups[index + 1][1]) / 2
                if index + 1 < len(row_groups)
                else center + (center - row_groups[index - 1][1]) / 2
            )
        bands[group] = (left, right, center, row_y)
    return bands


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
            bounds[group] = [cell[1], cell[3]]
        else:
            bounds[group][0] = min(bounds[group][0], cell[1])
            bounds[group][1] = max(bounds[group][1], cell[3])
    return bounds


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


def annotate_pdf(raw, headers_by_page, grouped, totals, operation):
    output = fitz.open(stream=raw, filetype="pdf")
    font = fitz.Font("hebo")
    annotation_color = (0.82, 0.04, 0.04)
    for page_number, headers in enumerate(headers_by_page):
        page = output[page_number]
        occupancy = _annotation_occupancy(page)
        reserved = []
        if page_number == 0:
            summary = (
                f"{totals['containers']} CONTAINERS"
                f"  |  {totals['total_moves']} MOVES"
                f"  |  {totals['twin_moves']} TWINS"
            )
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
        bands = _group_annotation_bands(page, page_groups)
        grid_bounds = _group_grid_bounds(page, page_groups)
        group_rows = {
            group: sum(header["y"] for header in values) / len(values)
            for group, values in page_groups.items()
        }

        for group in page_groups:
            decks = grouped[group]
            group_total = _group_deck_totals(decks)
            if group_total["containers"] == 0:
                continue
            details = (
                f"{group} | U - {decks['under_deck']['containers']}. "
                f"D - {decks['on_deck']['containers']}. "
                f"= {group_total['containers']}\nTTL MOVES, "
                f"{group_total['moves_20ft'] + group_total['moves_40ft']} "
                f"({group_total['twin_moves']} TWINS)"
            )
            lines = details.splitlines()
            band_left, band_right, center_x, center_y = bands[group]
            available_width = band_right - band_left - 4
            font_size = min(
                5.2,
                5.2
                * available_width
                / max(font.text_length(line, fontsize=5.2) for line in lines),
            )
            if font_size < 4:
                raise ValueError(
                    f"אין רוחב פנוי מספיק להצגת הסיכום של Bay {group}."
                )
            row_y = round(center_y, 1)
            bounds = grid_bounds.get(group)
            if bounds is None:
                raise ValueError(
                    f"לא נמצאה מסגרת Bay עבור הסיכום של {group}."
                )
            placement_bands = [(row_y + 2, bounds[0] - 2)]
            earlier_rows = [
                grid_bounds[other_group][1]
                for other_group, other_row in group_rows.items()
                if other_row < center_y - 1 and other_group in grid_bounds
            ]
            if earlier_rows:
                placement_bands.append(
                    (max(earlier_rows) + 4, row_y - 3)
                )
            rect = None
            while font_size >= 4:
                rect_width = math.ceil(
                    max(
                        font.text_length(line, fontsize=font_size)
                        for line in lines
                    )
                    + 4
                )
                rect_height = math.ceil(font_size * 2.7)
                for annotation_top, annotation_bottom in placement_bands:
                    if annotation_bottom - annotation_top < rect_height:
                        continue
                    rect = _find_clear_annotation_rect(
                        page,
                        occupancy,
                        rect_width,
                        rect_height,
                        (band_left, band_right),
                        (annotation_top, annotation_bottom),
                        center_x,
                        (annotation_top + annotation_bottom) / 2,
                        reserved,
                    )
                    if rect:
                        break
                if rect is not None:
                    break
                font_size = round(font_size - 0.2, 1)
            if rect is None:
                raise ValueError(
                    f"אין מרווח פנוי להצגת הסיכום של Bay {group} בלי לכסות את התוכנית."
                )
            reserved.append(rect)
            inserted = page.insert_textbox(
                rect,
                details,
                fontname="hebo",
                fontsize=font_size,
                lineheight=1.0,
                align=1,
                color=annotation_color,
            )
            if inserted < 0:
                raise ValueError(
                    f"לא ניתן להתאים את הסיכום של Bay {group} למרווח הפנוי."
                )
    return output.tobytes(garbage=4, deflate=True)

if uploaded:
    raw = uploaded.getvalue()
    try:
        doc = fitz.open(stream=raw, filetype="pdf")
        text = "\n".join(page.get_text() for page in doc)
        operation = detect_type(text)
        if operation == "לא זוהה":
            st.error("לא זוהה בכותרת הקובץ POD או POL, ולכן סוג הפעולה אינו ברור.")
        else:
            slots, headers_by_page = parse_bayplan(
                doc, discharge=operation == "פריקה"
            )
            grouped = complete_bay_groups(
                summarize_slots(slots), headers_by_page
            )
            totals = summarize_totals(grouped)

            st.success(f"קובץ נטען · {len(doc)} עמודים · סוג פעולה: {operation}")
            summary_columns = st.columns(3)
            summary_columns[0].metric("מכולות", totals["containers"])
            summary_columns[1].metric("תנועות מנוף", totals["total_moves"])
            summary_columns[2].metric("Twin", totals["twin_moves"])

            extra_columns = st.columns(3)
            extra_columns[0].metric("תנועות 20ft", totals["moves_20ft"])
            extra_columns[1].metric("תנועות 40ft", totals["moves_40ft"])
            extra_columns[2].metric("מרפסות", totals["balconies"])

            st.subheader("פירוט לפי קבוצת Bay ומיקום")
            st.dataframe(report_rows(grouped), hide_index=True, use_container_width=True)

            pdf_bytes = annotate_pdf(
                raw, headers_by_page, grouped, totals, operation
            )
            csv_bytes = report_csv(grouped, totals).encode("utf-8")
            download_columns = st.columns(2)
            download_columns[0].download_button(
                "הורד Bayplan מסומן",
                pdf_bytes,
                file_name="bayplan_report.pdf",
                mime="application/pdf",
            )
            download_columns[1].download_button(
                "הורד טבלת CSV",
                csv_bytes,
                file_name="bayplan_summary.csv",
                mime="text/csv",
            )
    except (fitz.FileDataError, BayplanParseError, ValueError) as error:
        st.error(f"לא ניתן להפיק דוח מהקובץ: {error}")
else:
    st.write("לאחר העלאת הקובץ יוצגו סיכום כללי ופירוט לפי קבוצת Bay.")

st.divider()
st.caption(
    "הקובץ המקורי נשמר ללא שינוי. ה‑PDF להורדה כולל סיכום כללי ופירוט לכל קבוצת "
    "Bay באדום, במרווחים פנויים בלבד."
)
