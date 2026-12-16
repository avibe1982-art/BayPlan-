import unittest
from unittest.mock import patch

import pymupdf

from bayplan_counts import BaySlot, summarize_slots, summarize_totals
from bayplan_pdf import (
    _axis_labels,
    _containing_cell,
    _grid_cells,
    _plus_centers,
    collect_bay_headers,
    parse_bayplan,
)


class BayplanPdfGeometryTests(unittest.TestCase):
    def test_grid_detector_accepts_fourteen_point_cells(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        left, top, right, bottom = 10, 20, 24.1, 33.1
        page.draw_line((left, top), (right, top))
        page.draw_line((left, bottom), (right, bottom))
        page.draw_line((left, top), (left, bottom))
        page.draw_line((right, top), (right, bottom))

        cells = _grid_cells(page)

        self.assertTrue(
            any(
                abs(cell[0] - left) < 0.2
                and abs(cell[1] - top) < 0.2
                and abs(cell[2] - right) < 0.2
                and abs(cell[3] - bottom) < 0.2
                for cell in cells
            )
        )

    def test_axis_labels_include_row_zero(self):
        doc = pymupdf.open()
        page = doc.new_page(width=220, height=100)
        header = {"bay": 15, "x": 40, "y": 38}
        for x, value in zip((20, 34, 48, 62, 76, 90), (0, 1, 3, 5, 7, 9)):
            page.insert_text((x, 52), str(value), fontsize=8)

        labels = _axis_labels(page.get_text("words"), header, [header])

        self.assertIn(0, [value for _, value in labels])

    def test_standalone_even_bay_headers_allow_distant_count_labels(self):
        doc = pymupdf.open()
        page = doc.new_page(width=220, height=160)
        page.insert_text((20, 40), "50", fontsize=8)
        page.insert_text((98, 40), "0/20", fontsize=8)
        page.insert_text((20, 90), "62", fontsize=8)
        page.insert_text((98, 90), "0/43", fontsize=8)
        page.insert_text((20, 130), "10", fontsize=8)
        page.insert_text((98, 145), "0/20", fontsize=8)

        headers = collect_bay_headers(page)

        self.assertEqual([header["bay"] for header in headers], [50, 62])

    def test_row_numbers_near_a_bay_count_are_not_headers(self):
        class Page:
            def get_text(self, mode):
                return [
                    (150, 20, 158, 30, "03"),
                    (160, 20, 172, 30, "(02)"),
                    (100, 27, 105, 33, "12"),
                    (180, 23, 195, 28, "20/28"),
                ]

        headers = collect_bay_headers(Page())

        self.assertEqual([header["bay"] for header in headers], [3])

    def test_marker_must_be_inside_a_grid_cell(self):
        cell = (10, 20, 24, 34)

        self.assertEqual(_containing_cell([cell], 17, 27), cell)
        self.assertIsNone(_containing_cell([cell], 25, 27))

    def test_filled_cells_are_detected_without_complete_border_lines(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.draw_rect((10, 20, 17.8, 26.7), color=None, fill=(1, 1, 1))

        cells = _grid_cells(page)

        self.assertIsNotNone(_containing_cell(cells, 14, 23))

    def test_empty_cells_inside_column_outline_are_detected(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.draw_rect((10, 20, 20, 50))
        for y in (20, 30, 40, 50):
            page.draw_line((10, y), (20, y))

        cells = _grid_cells(page)

        self.assertIsNotNone(_containing_cell(cells, 15, 25))
        self.assertIsNotNone(_containing_cell(cells, 15, 35))
        self.assertIsNotNone(_containing_cell(cells, 15, 45))
        self.assertIsNone(_containing_cell(cells, 15, 55))

    def test_plus_markers_at_both_document_scales(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.draw_line((18.35, 20), (21.65, 20))
        page.draw_line((20, 18.5), (20, 21.5))
        page.draw_line((37.05, 40), (42.95, 40))
        page.draw_line((40, 37.4), (40, 42.6))

        centers = _plus_centers(page)

        self.assertIn((20, 20), centers)
        self.assertIn((40, 40), centers)

    def test_loading_code_uses_containing_cell_not_nearby_tier(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.insert_text((11, 25), "SAV", fontsize=4)
        header = {"bay": 3, "x": 20, "y": 10}
        cell = (10, 19, 30, 30)
        correct_slot = BaySlot(3, 1, 10, "under_deck")
        wrong_slot = BaySlot(3, 1, 12, "under_deck")
        with (
            patch("bayplan_pdf.collect_bay_headers", return_value=[header]),
            patch("bayplan_pdf._grid_cells", return_value=[cell]),
            patch("bayplan_pdf._plus_centers", return_value=set()),
            patch("bayplan_pdf._red_deck_lines", return_value=[15]),
            patch("bayplan_pdf._tier_axis_labels", return_value=[]),
            patch("bayplan_pdf._axis_labels", return_value=[]),
            patch("bayplan_pdf._assign_cell", return_value=correct_slot),
            patch("bayplan_pdf._assign_marker", return_value=wrong_slot),
        ):
            slots, _ = parse_bayplan(doc, discharge=False)

        self.assertEqual(slots, [BaySlot(3, 1, 10, "under_deck", "SAV")])

    def test_outlined_empty_partner_prevents_false_balcony(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.insert_text((11, 25), "SAV", fontsize=4)
        header = {"bay": 3, "x": 20, "y": 10}
        occupied = (10, 19, 30, 30)
        empty = (40, 19, 60, 30)

        def grid_cells(page, include_column_cells=True):
            return [occupied, empty] if include_column_cells else [occupied]

        def assign_cell(cell, *args):
            return BaySlot(3 if cell == occupied else 1, 1, 10, "under_deck")

        with (
            patch("bayplan_pdf.collect_bay_headers", return_value=[header]),
            patch("bayplan_pdf._grid_cells", side_effect=grid_cells),
            patch("bayplan_pdf._plus_centers", return_value=set()),
            patch("bayplan_pdf._red_deck_lines", return_value=[15]),
            patch("bayplan_pdf._tier_axis_labels", return_value=[]),
            patch("bayplan_pdf._axis_labels", return_value=[]),
            patch("bayplan_pdf._assign_cell", side_effect=assign_cell),
        ):
            slots, _ = parse_bayplan(doc, discharge=False)

        self.assertIn(BaySlot(1, 1, 10, "under_deck"), slots)
        self.assertEqual(summarize_totals(summarize_slots(slots))["balconies"], 0)

    def test_group_annotation_starts_with_bay_label(self):
        from app import annotate_pdf

        slots = [BaySlot(3, 1, 10, "under_deck", "SAV")]
        grouped = summarize_slots(slots)
        totals = summarize_totals(grouped)
        doc = pymupdf.open()
        doc.new_page(width=842, height=595)
        headers = [[{"bay": 3, "x": 100, "y": 40}]]

        with (
            patch("app._annotation_occupancy", return_value=None),
            patch("app._group_grid_bounds", return_value={"01-03": [40, 80, 240, 200]}),
            patch(
                "app._find_clear_annotation_rect",
                side_effect=[pymupdf.Rect(100, 10, 700, 30), pymupdf.Rect(50, 50, 230, 75)],
            ),
        ):
            result = annotate_pdf(doc.tobytes(), headers, grouped, totals, "טעינה")

        text = pymupdf.open(stream=result, filetype="pdf")[0].get_text()
        self.assertIn("(Bay 1-3) U 1, D 0 = 1", text)
        self.assertIn("TTL MOVES, 1 (0 TWINS)", text)

    def test_pdf_summary_includes_container_sizes_and_existing_totals(self):
        from app import annotate_pdf

        slots = [
            BaySlot(13, 1, 10, "under_deck", "HBT"),
            BaySlot(15, 1, 10, "under_deck", "HBT"),
            BaySlot(13, 3, 10, "under_deck", "HBT"),
            BaySlot(15, 3, 10, "under_deck", "+"),
        ]
        totals = summarize_totals(summarize_slots(slots))
        doc = pymupdf.open()
        doc.new_page(width=842, height=595)

        result = annotate_pdf(doc.tobytes(), [[]], {}, totals, "טעינה")
        output = pymupdf.open(stream=result, filetype="pdf")
        text = output[0].get_text()

        for expected in (
            "3 CONTAINERS",
            "2 20FT",
            "1 40FT",
            "2 MOVES",
            "1 TWINS",
            "0 BALCONIES",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
