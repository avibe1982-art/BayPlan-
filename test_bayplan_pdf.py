import unittest
from unittest.mock import patch

import pymupdf

from bayplan_counts import BaySlot, summarize_slots, summarize_totals
from bayplan_pdf import (
    _axis_labels,
    _containing_cell,
    _grid_cells,
    _plus_centers,
    _tier_axis_labels,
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

    def test_restow_grid_does_not_split_filled_cell_at_internal_line(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.draw_rect(pymupdf.Rect(10, 20, 20, 32), fill=(0, 0.4, 0))
        page.draw_line((10, 28), (20, 28))
        for x in (10, 20):
            page.draw_line((x, 20), (x, 28))
            page.draw_line((x, 28), (x, 32))

        cells = _grid_cells(page, include_partial_cells=True)

        self.assertIn((10, 20, 20, 32), cells)
        self.assertNotIn((10, 20, 20, 28), cells)
        self.assertNotIn((10, 28, 20, 32), cells)

    def test_axis_labels_include_row_zero(self):
        doc = pymupdf.open()
        page = doc.new_page(width=220, height=100)
        header = {"bay": 15, "x": 40, "y": 38}
        for x, value in zip((20, 34, 48, 62, 76, 90), (0, 1, 3, 5, 7, 9)):
            page.insert_text((x, 52), str(value), fontsize=8)

        labels = _axis_labels(page.get_text("words"), header, [header])

        self.assertIn(0, [value for _, value in labels])

    def test_sparse_tier_axis_labels_are_detected(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=160)
        for y, tier in zip((30, 45, 60, 75, 90, 105), (92, 90, 88, 86, 84, 82)):
            page.insert_text((20, y), str(tier), fontsize=8)

        labels = _tier_axis_labels(page.get_text("words"))

        self.assertEqual({tier for _, _, tier in labels}, {82, 84, 86, 88, 90, 92})

    def test_restow_tiers_are_counted_from_the_bottom_cell(self):
        from app import _count_restow_stack

        cells = [(0, 20, 10, 30), (0, 10, 10, 20), (0, 0, 10, 10)]
        stack = [(25, cells[0]), (15, cells[1]), (5, cells[2])]

        self.assertEqual(
            _count_restow_stack(stack, base_tier=82, fallback_pitch=10),
            {cells[0]: 82, cells[1]: 84, cells[2]: 86},
        )

    def test_restow_tiers_preserve_a_physical_gap_between_cells(self):
        from app import _count_restow_stack

        cells = [(0, 20, 10, 30), (0, 0, 10, 10)]

        self.assertEqual(
            _count_restow_stack(
                [(25, cells[0]), (5, cells[1])],
                base_tier=2,
                fallback_pitch=10,
            ),
            {cells[0]: 2, cells[1]: 6},
        )

    def test_restow_annotations_use_position_field_and_light_orange_fill(self):
        from app import annotate_pdf
        from bayplan_restows import Restow

        document = pymupdf.open()
        document.new_page(width=1200, height=200)
        discharge_cell = (20, 20, 30, 30)
        loading_cell = (40, 20, 50, 30)
        restow = Restow("030182", "050184", 20)
        totals = summarize_totals({})

        for operation, cells, expected_cell in (
            (
                "פריקה",
                {
                    discharge_cell: (3, 1, 82, "on_deck"),
                    loading_cell: (5, 1, 84, "on_deck"),
                },
                discharge_cell,
            ),
            (
                "טעינה",
                {
                    discharge_cell: (3, 1, 82, "on_deck"),
                    loading_cell: (5, 1, 84, "on_deck"),
                },
                loading_cell,
            ),
        ):
            with (
                patch("app._restow_cell_keys", return_value=cells),
                patch("app._annotation_occupancy", return_value=None),
                patch("app._group_grid_bounds", return_value={}),
                patch(
                    "app._find_clear_annotation_rect",
                    return_value=pymupdf.Rect(1, 1, 1190, 28),
                ),
            ):
                result = annotate_pdf(
                    document.tobytes(),
                    [[]],
                    {},
                    totals,
                    operation,
                    restows=[restow],
                )

            with pymupdf.open(stream=result, filetype="pdf") as output:
                highlights = [
                    drawing
                    for drawing in output[0].get_drawings()
                    if drawing["fill"] is not None
                    and all(
                        abs(actual - expected) < 0.001
                        for actual, expected in zip(
                            drawing["fill"], (1.0, 0.74, 0.42)
                        )
                    )
                ]

            self.assertEqual(len(highlights), 1)
            self.assertTrue(
                pymupdf.Rect(*expected_cell).contains(highlights[0]["rect"])
            )

            for actual, expected in zip(
                highlights[0]["color"], (0.88, 0.38, 0.05)
            ):
                self.assertAlmostEqual(actual, expected, places=3)
            self.assertAlmostEqual(highlights[0]["fill_opacity"], 0.35)

    def test_loading_restow_rejects_cell_with_loading_code(self):
        from app import annotate_pdf
        from bayplan_restows import Restow

        document = pymupdf.open()
        page = document.new_page(width=1200, height=200)
        page.insert_text((21, 28), "SAD", fontsize=4)
        with (
            patch("app._restow_cell_keys", return_value={
                (20, 20, 40, 32): (5, 1, 84, "on_deck")
            }),
            patch("app._annotation_occupancy", return_value=None),
        ):
            with self.assertRaisesRegex(ValueError, "050184.*SAD"):
                annotate_pdf(
                    document.tobytes(), [[]], {}, summarize_totals({}),
                    "טעינה", restows=[Restow("030182", "050184", 20)],
                )

    def test_restow_markers_identify_40ft_pair_and_20ft_twin_cells(self):
        from app import _restow_cell_marker
        from bayplan_restows import Restow

        forty_foot = Restow("040184", "040184", 40)
        forty_foot_targets = {(3, 1, 84), (5, 1, 84)}
        self.assertEqual(
            _restow_cell_marker(forty_foot, (3, 1, 84), forty_foot_targets),
            "R",
        )
        self.assertEqual(
            _restow_cell_marker(forty_foot, (5, 1, 84), forty_foot_targets),
            "+",
        )

        twenty_foot = Restow("010382", "010382", 20)
        twin_targets = {(1, 1, 82), (3, 1, 82)}
        self.assertEqual(
            _restow_cell_marker(twenty_foot, (1, 1, 82), twin_targets),
            "R",
        )
        self.assertEqual(
            _restow_cell_marker(twenty_foot, (3, 1, 82), twin_targets),
            "R",
        )

    def test_restow_annotation_draws_40ft_R_plus_and_20ft_twin_R_markers(self):
        from app import annotate_pdf
        from bayplan_restows import Restow

        headers = [[
            {"bay": 41, "x": 300, "y": 40},
            {"bay": 43, "x": 500, "y": 40},
        ]]
        cells = {
            (30, 80, 40, 90): (41, 1, 84, "on_deck"),
            (70, 80, 80, 90): (43, 1, 84, "on_deck"),
        }
        grouped = summarize_slots([
            BaySlot(41, 1, 82, "on_deck"),
            BaySlot(43, 1, 82, "on_deck"),
        ])

        for entries, expected in (
            ([Restow("010182", "420184", 40)], {"R", "+"}),
            (
                [
                    Restow("010182", "410184", 20),
                    Restow("030182", "430184", 20),
                ],
                {"R"},
            ),
        ):
            with self.subTest(expected=expected):
                document = pymupdf.open()
                document.new_page(width=1200, height=300)
                with (
                    patch("app._restow_cell_keys", return_value=cells),
                    patch("app._annotation_occupancy", return_value=None),
                    patch("app._group_grid_bounds", return_value={
                        "41-43": [20, 70, 100, 120],
                    }),
                    patch("app._find_clear_annotation_rect", side_effect=[
                        pymupdf.Rect(1, 1, 1190, 28),
                        pymupdf.Rect(20, 40, 100, 60),
                    ]),
                ):
                    result = annotate_pdf(
                        document.tobytes(), headers, grouped,
                        summarize_totals(grouped), "טעינה",
                        restows=entries,
                    )

                with pymupdf.open(stream=result, filetype="pdf") as output:
                    words = output[0].get_text("words")
                cell_markers = {
                    word[4]
                    for word in words
                    if word[4] in {"R", "+"}
                    and any(
                        rect[0] < (word[0] + word[2]) / 2 < rect[2]
                        and rect[1] < (word[1] + word[3]) / 2 < rect[3]
                        for rect in cells
                    )
                }
                self.assertEqual(cell_markers, expected)

    def test_bay_and_global_summaries_include_restow_twin_in_both_operations(self):
        from app import annotate_pdf
        from bayplan_restows import Restow

        restows = [
            Restow("010182", "050184", 20),
            Restow("030182", "070184", 20),
        ]
        cells = {
            (30, 80, 40, 90): (1, 1, 82, "on_deck"),
            (50, 80, 60, 90): (3, 1, 82, "on_deck"),
            (70, 80, 80, 90): (5, 1, 84, "on_deck"),
            (90, 80, 100, 90): (7, 1, 84, "on_deck"),
        }
        slots = [
            BaySlot(1, 1, 10, "under_deck", "HBT"),
            BaySlot(5, 1, 10, "under_deck", "HBT"),
        ]
        grouped = summarize_slots(slots)
        totals = summarize_totals(grouped)
        totals["containers"] += 2
        totals["containers_20ft"] += 2
        totals["moves_20ft"] += 1
        totals["total_moves"] += 1
        totals["twin_moves"] += 1
        headers = [[
            {"bay": 1, "x": 100, "y": 40},
            {"bay": 3, "x": 160, "y": 40},
            {"bay": 5, "x": 400, "y": 40},
            {"bay": 7, "x": 460, "y": 40},
        ]]

        for operation, target in (("פריקה", "1-3"), ("טעינה", "5-7")):
            with self.subTest(operation=operation):
                document = pymupdf.open()
                document.new_page(width=1200, height=300)
                with (
                    patch("app._restow_cell_keys", return_value=cells),
                    patch("app._annotation_occupancy", return_value=None),
                    patch("app._group_grid_bounds", return_value={
                        "01-03": [40, 80, 220, 200],
                        "05-07": [340, 80, 520, 200],
                    }),
                    patch("app._find_clear_annotation_rect", side_effect=[
                        pymupdf.Rect(1, 1, 1190, 28),
                        pymupdf.Rect(40, 40, 220, 60),
                        pymupdf.Rect(340, 40, 520, 60),
                    ]),
                ):
                    result = annotate_pdf(
                        document.tobytes(), headers, grouped, totals, operation,
                        slots=slots, restows=restows,
                    )

                with pymupdf.open(stream=result, filetype="pdf") as output:
                    text = output[0].get_text()
                self.assertIn("4 CONTAINERS", text)
                self.assertIn("3 MOVES", text)
                self.assertIn("1 TWINS", text)
                self.assertIn("2 RESTOWS", text)
                self.assertIn(
                    f"(Bay {target}), U1, MOVES 2, TWINS 1, R2, =3", text
                )
                other = "5-7" if target == "1-3" else "1-3"
                self.assertIn(f"(Bay {other}), U1, MOVES 1, =1", text)
                self.assertNotIn("TWINS 0", text)
                self.assertNotIn("R0", text)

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

    def test_partial_cells_can_be_detected_for_restow_mapping(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.draw_line((10, 20), (10, 50))
        page.draw_line((20, 20), (20, 50))
        for y in (20, 25, 35, 45, 50):
            page.draw_line((10, y), (20, y))

        regular_cells = _grid_cells(page)
        partial_cells = _grid_cells(page, include_partial_cells=True)

        self.assertIsNone(_containing_cell(regular_cells, 15, 22.5))
        self.assertIsNotNone(_containing_cell(partial_cells, 15, 22.5))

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

    def test_adjacent_merged_codes_are_read_from_separate_cells(self):
        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        page.insert_text((10, 15), "HBTHBT", fontname="cour", fontsize=3)
        headers = [{"bay": 1, "x": 20, "y": 5}]
        cells = [(10, 10, 15.4, 18), (15.4, 10, 20.8, 18)]

        def assign_cell(cell, *args):
            return BaySlot(1 if cell == cells[0] else 3, 1, 10, "under_deck")

        for discharge in (False, True):
            with (
                self.subTest(discharge=discharge),
                patch("bayplan_pdf.collect_bay_headers", return_value=headers),
                patch("bayplan_pdf._grid_cells", return_value=cells),
                patch("bayplan_pdf._plus_centers", return_value=set()),
                patch("bayplan_pdf._red_deck_lines", return_value=[8]),
                patch("bayplan_pdf._tier_axis_labels", return_value=[]),
                patch("bayplan_pdf._axis_labels", return_value=[]),
                patch("bayplan_pdf._assign_cell", side_effect=assign_cell),
            ):
                slots, _ = parse_bayplan(doc, discharge=discharge)
                self.assertEqual(
                    set(slots),
                    {BaySlot(1, 1, 10, "under_deck", "HBT"),
                     BaySlot(3, 1, 10, "under_deck", "HBT")},
                )
                total = summarize_totals(summarize_slots(slots))
                self.assertEqual(
                    (total["containers"], total["total_moves"], total["twin_moves"]),
                    (2, 1, 1),
                )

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
                side_effect=[
                    pymupdf.Rect(100, 10, 700, 30),
                    pymupdf.Rect(50, 50, 230, 75),
                ],
            ) as clear_rect_finder,
        ):
            result = annotate_pdf(doc.tobytes(), headers, grouped, totals, "טעינה")

        self.assertEqual(clear_rect_finder.call_args.args[6], 140)
        x_bounds = clear_rect_finder.call_args.args[4]
        self.assertAlmostEqual(sum(x_bounds) / 2, 140)
        self.assertLessEqual(x_bounds[1] - x_bounds[0] - clear_rect_finder.call_args.args[2], 2)
        page = pymupdf.open(stream=result, filetype="pdf")[0]
        text = page.get_text()
        self.assertIn("(Bay 1-3), U1, MOVES 1, =1", text)
        summary_spans = [
            span
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line["spans"]
            if span["text"].startswith("(Bay 1-3)")
        ]
        self.assertTrue(summary_spans)
        self.assertGreaterEqual(summary_spans[0]["size"], 5.1)

    def test_group_annotation_falls_back_to_lower_bay_only(self):
        from app import annotate_pdf

        slots = [BaySlot(53, 1, 10, "under_deck", "HBT")]
        grouped = summarize_slots(slots)
        doc = pymupdf.open()
        doc.new_page(width=842, height=595)
        headers = [[{"bay": 53, "x": 180, "y": 40}, {"bay": 55, "x": 100, "y": 40}]]
        with (
            patch("app._annotation_occupancy", return_value=None),
            patch("app._group_grid_bounds", return_value={"53-55": [40, 80, 240, 200]}),
            patch(
                "app._find_clear_annotation_rect",
                side_effect=[pymupdf.Rect(100, 10, 700, 30)] + [None] * 5,
            ),
            patch(
                "app._empty_slot_label_rect",
                return_value=(pymupdf.Rect(150, 100, 230, 107), 0.8, True),
            ) as fallback,
        ):
            annotate_pdf(
                doc.tobytes(), headers, grouped, summarize_totals(grouped),
                "פריקה", slots=slots,
            )
        self.assertEqual(fallback.call_args.args[3:5], ("53-55", 53))
        self.assertEqual(fallback.call_args.args[6], 180)

    def test_summary_uses_only_empty_slot_rectangles(self):
        from app import _empty_slot_label_rect

        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        empty_cells = [(10 + 10 * index, 20, 20 + 10 * index, 30) for index in range(5)]
        occupied_cell = (60, 20, 70, 30)
        other_bay_empty_cell = (70, 20, 80, 30)
        cells = empty_cells + [occupied_cell, other_bay_empty_cell]
        slots = [
            BaySlot(13, index + 1, 10, "under_deck")
            for index in range(5)
        ] + [
            BaySlot(15, 1, 10, "under_deck", "HBT"),
            BaySlot(15, 2, 10, "under_deck"),
        ]
        slots_by_cell = {
            cell: slot for cell, slot in zip(cells, slots)
        }

        with (
            patch("app._grid_cells", return_value=cells),
            patch("app._axis_labels", return_value=[]),
            patch("app._tier_axis_labels", return_value=[]),
            patch("app._red_deck_lines", return_value=[15]),
            patch("app._assign_cell", side_effect=lambda cell, *args: slots_by_cell[cell]),
        ):
            placement = _empty_slot_label_rect(
                page,
                [{"bay": 13, "x": 20, "y": 10}, {"bay": 15, "x": 60, "y": 10}],
                slots,
                "13-15",
                target_bay=13,
                text_width=20,
                target_x=75,
                grid_bounds=(10, 20, 80, 30),
                reserved=[],
            )

        rect, scale, cover_grid = placement
        self.assertLessEqual(rect.x1, occupied_cell[0])
        self.assertGreaterEqual(scale, 0.55 - 1e-6)
        self.assertTrue(cover_grid)

    def test_group_total_is_separate_and_uses_a_different_color(self):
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
                side_effect=[
                    pymupdf.Rect(100, 10, 700, 30),
                ] + [None] * 5,
            ),
            patch(
                "app._empty_slot_label_rect",
                return_value=(pymupdf.Rect(80, 100, 180, 107), 0.8, True),
            ),
        ):
            result = annotate_pdf(
                doc.tobytes(), headers, grouped, totals, "טעינה", slots=slots
            )

        page = pymupdf.open(stream=result, filetype="pdf")[0]
        spans = [
            span
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line["spans"]
        ]
        text = "".join(span["text"] for span in spans)
        total_spans = [span for span in spans if span["text"].startswith("=")]
        prefix_color = next(
            span["color"]
            for span in spans
            if span["text"].startswith("(Bay 1-3)")
        )

        self.assertIn("(Bay 1-3), U1, MOVES 1", text)
        self.assertIn("=1", text)
        self.assertTrue(total_spans)
        self.assertTrue(all(span["color"] != prefix_color for span in total_spans))

    def test_group_annotation_shows_only_decks_with_containers(self):
        from app import annotate_pdf

        under = BaySlot(3, 1, 10, "under_deck", "SAV")
        on = BaySlot(3, 1, 82, "on_deck", "SAV")
        for slots, expected in (
            ([under], "(Bay 1-3), U1, MOVES 1, =1"),
            ([on], "(Bay 1-3), D1, MOVES 1, =1"),
            ([under, on], "(Bay 1-3), U1, D1, MOVES 2, =2"),
        ):
            with self.subTest(expected=expected):
                grouped = summarize_slots(slots)
                doc = pymupdf.open()
                doc.new_page(width=842, height=595)
                with (
                    patch("app._annotation_occupancy", return_value=None),
                    patch("app._group_grid_bounds", return_value={"01-03": [40, 80, 240, 200]}),
                    patch(
                        "app._find_clear_annotation_rect",
                        side_effect=[
                            pymupdf.Rect(100, 10, 700, 30),
                            pymupdf.Rect(50, 50, 230, 75),
                        ],
                    ),
                ):
                    result = annotate_pdf(
                        doc.tobytes(),
                        [[{"bay": 3, "x": 100, "y": 40}]],
                        grouped,
                        summarize_totals(grouped),
                        "טעינה",
                    )
                with pymupdf.open(stream=result, filetype="pdf") as output:
                    self.assertIn(expected, output[0].get_text())

    def test_combined_pdf_shows_separate_and_combined_values(self):
        from app import combined_pdf, combined_rows

        def make_analysis(operation, slots, header_bays):
            doc = pymupdf.open()
            doc.new_page(width=842, height=595)
            grouped = summarize_slots(slots)
            return {
                "raw": doc.tobytes(), "operation": operation, "slots": slots,
                "headers": [[{"bay": bay, "x": 100 + i * 200, "y": 40}
                             for i, bay in enumerate(header_bays)]],
                "grouped": grouped, "totals": summarize_totals(grouped),
            }

        discharge = make_analysis("פריקה", [
            BaySlot(1, 1, 10, "under_deck", "HBT"),
            BaySlot(3, 1, 10, "under_deck", "HBT"),
            BaySlot(5, 1, 10, "under_deck", "HBT"),
        ], [1, 5])
        loading = make_analysis("טעינה", [
            BaySlot(1, 1, 10, "under_deck", "SAV"),
            BaySlot(3, 1, 10, "under_deck", "+"),
        ], [1])
        rows = combined_rows(discharge, loading)
        self.assertEqual(rows, [
            {"bay": "05-07", "discharge": 1, "loading": None,
             "restows_discharge": 0, "restows_loading": 0,
             "empty_loading": 0,
             "containers": None, "moves": None},
            {"bay": "01-03", "discharge": 2, "loading": 1,
             "restows_discharge": 0, "restows_loading": 0,
             "empty_loading": 0,
             "containers": 3, "moves": 2},
        ])
        result = combined_pdf(discharge, loading)
        with pymupdf.open(stream=result, filetype="pdf") as output:
            self.assertEqual(len(output), 1)
            self.assertGreater(output[0].rect.width, output[0].rect.height)
            text = output[0].get_text()
            self.assertIn("01-03", text)
            self.assertIn("05-07", text)
            self.assertIn("N/A", text)
            self.assertIn("מכולות", text)
            high_bay = output[0].search_for("05-07")[0]
            low_bay = output[0].search_for("01-03")[0]
            self.assertLess(high_bay.x1, low_bay.x0)
            self.assertGreater(low_bay.x0, 900)
            hull = next(path for path in output[0].get_drawings()
                        if path["rect"] == pymupdf.Rect(42, 526, 1032, 562))
            self.assertTrue(any(
                item[0] == "l" and item[1] == pymupdf.Point(1032, 526)
                and item[2] == pymupdf.Point(954, 562)
                for item in hull["items"]
            ))

    def test_map_for_one_operation_includes_restows_and_marks_missing_data(self):
        from app import combined_pdf, combined_rows

        slots = [BaySlot(1, 1, 10, "under_deck", "HBT")]
        grouped = summarize_slots(slots)
        analysis = {
            "grouped": grouped,
            "totals": summarize_totals(grouped),
            "restows": {"01-03": {"restows": 2, "restow_moves": 1}},
        }
        for discharge, loading in ((analysis, None), (None, analysis)):
            with self.subTest(discharge=discharge is not None):
                row = combined_rows(discharge, loading)[0]
                self.assertEqual(row["containers"], 3)
                self.assertEqual(row["moves"], 2)
                self.assertEqual(row["discharge"], 1 if discharge else None)
                self.assertEqual(row["loading"], 1 if loading else None)
                self.assertEqual(row["restows_discharge"], 2 if discharge else None)
                self.assertEqual(row["restows_loading"], 2 if loading else None)
                self.assertEqual(row["empty_loading"], 0 if loading else None)

                with pymupdf.open(
                    stream=combined_pdf(discharge, loading), filetype="pdf"
                ) as output:
                    page = output[0]
                    self.assertIn("סה״כ תנועות בקובץ", page.get_text())
                    self.assertNotIn("משני הקבצים", page.get_text())
                    for rect, expected in (
                        ((930, 156, 1120, 198), "3"),
                        ((640, 156, 830, 198), "2"),
                        ((380, 156, 560, 198), "2" if discharge else "N/A"),
                        ((120, 156, 300, 198), "2" if loading else "N/A"),
                        ((977, 329, 1028, 352), "1" if discharge else "N/A"),
                        ((977, 363, 1028, 386), "1" if loading else "N/A"),
                        ((977, 397, 1028, 420), "2" if discharge else "N/A"),
                        ((977, 431, 1028, 454), "2" if loading else "N/A"),
                        ((977, 465, 1028, 488), "0" if loading else "N/A"),
                    ):
                        self.assertEqual(
                            page.get_textbox(pymupdf.Rect(*rect)).strip(), expected
                        )

    def test_map_requires_at_least_one_plan(self):
        from app import combined_pdf

        with self.assertRaisesRegex(ValueError, "פריקה או טעינה"):
            combined_pdf(None, None)

    def test_map_for_one_operation_without_restow_list(self):
        from app import combined_pdf, combined_rows

        grouped = summarize_slots([BaySlot(1, 1, 10, "under_deck", "HBT")])
        analysis = {"grouped": grouped, "totals": summarize_totals(grouped)}
        for discharge, loading in ((analysis, None), (None, analysis)):
            with self.subTest(discharge=discharge is not None):
                row = combined_rows(discharge, loading)[0]
                self.assertEqual((row["containers"], row["moves"]), (1, 1))
                self.assertEqual(row["restows_discharge"], 0 if discharge else None)
                self.assertEqual(row["restows_loading"], 0 if loading else None)
                with pymupdf.open(
                    stream=combined_pdf(discharge, loading), filetype="pdf"
                ) as output:
                    self.assertIn("N/A", output[0].get_text())

    def test_crane_and_adjacent_bay_summaries(self):
        from app import (
            _maximum_simultaneous_cranes,
            _top_bay_workloads,
            combined_pdf,
        )

        rows = [
            {"bay": "01-03", "containers": 51, "moves": 12},
            {"bay": "05-07", "containers": 50, "moves": 15},
            {"bay": "09-11", "containers": 70, "moves": 25},
            {"bay": "13-15", "containers": 80, "moves": 35},
            {"bay": "17-19", "containers": 90, "moves": 45},
            {"bay": "25-27", "containers": 100, "moves": 40},
            {"bay": "29-31", "containers": 110, "moves": 50},
            {"bay": "37-39", "containers": 120, "moves": 60},
            {"bay": "41-43", "containers": 130, "moves": 65},
            {"bay": "49-51", "containers": None, "moves": None},
        ]
        cranes = _maximum_simultaneous_cranes(rows)
        self.assertEqual([row["bay"] for row in cranes], [
            "01-03", "09-11", "17-19", "25-27", "37-39",
        ])
        self.assertNotIn("05-07", [row["bay"] for row in cranes])
        more_crane_bays = [
            {"bay": f"{start:02d}-{start + 2:02d}", "containers": 51, "moves": 1}
            for start in range(1, 74, 8)
        ]
        self.assertEqual(
            len(_maximum_simultaneous_cranes(more_crane_bays)), 8
        )
        container_pairs = _top_bay_workloads(rows, "containers")
        move_pairs = _top_bay_workloads(rows, "moves")
        self.assertEqual(container_pairs[0], {
            "bays": "37-39 + 41-43", "value": 250, "start": 37,
        })
        self.assertEqual(move_pairs[0], {
            "bays": "37-39 + 41-43", "value": 125, "start": 37,
        })
        self.assertEqual(len(container_pairs), 4)
        self.assertNotIn("49-51", " ".join(pair["bays"] for pair in container_pairs))
        pair_starts = (1, 5, 13, 17, 25, 29, 37, 41, 49, 53, 61, 65)
        many_adjacent = [
            {"bay": f"{start:02d}-{start + 2:02d}", "containers": 60, "moves": 60}
            for start in pair_starts
        ]
        self.assertEqual(len(_top_bay_workloads(many_adjacent, "containers")), 6)

        grouped = {}
        for row in rows:
            if row["containers"] is None:
                continue
            totals = {
                "containers": row["containers"],
                "containers_20ft": 0,
                "containers_40ft": row["containers"],
                "moves_20ft": 0,
                "moves_40ft": row["moves"],
                "twin_moves": 0,
                "balconies": 0,
            }
            grouped[row["bay"]] = {
                "on_deck": {key: 0 for key in totals},
                "under_deck": totals,
            }
        analysis_totals = {
            "containers": sum(row["containers"] or 0 for row in rows),
            "total_moves": sum(row["moves"] or 0 for row in rows),
        }
        analysis = {"grouped": grouped, "totals": analysis_totals}
        with pymupdf.open(
            stream=combined_pdf(analysis, None), filetype="pdf"
        ) as output:
            text = output[0].get_text()
            self.assertIn("כמות מקסימלית של מנופים", text)
            crane_text = output[0].get_text(clip=pymupdf.Rect(55, 670, 1135, 697))
            self.assertIn("5", crane_text)
            self.assertNotIn("01-03", crane_text)
            self.assertIn("מחסנים או צמדים עם הכי הרבה מכולות", text)
            self.assertIn("מחסנים או צמדים עם הכי הרבה תנועות", text)
            self.assertIn("37-39 + 41-43 : 250", text)
            self.assertIn("37-39 + 41-43 : 125", text)
            table_rows = [
                drawing for drawing in output[0].get_drawings()
                if 733 <= drawing["rect"].y0 < 835
                and abs(drawing["rect"].height - 16) < 0.1
            ]
            self.assertEqual(len(table_rows), 7)
            self.assertTrue(all(drawing["rect"].width <= 320 for drawing in table_rows))
            left_colors = {drawing["fill"] for drawing in table_rows if drawing["rect"].x0 < 590}
            right_colors = {drawing["fill"] for drawing in table_rows if drawing["rect"].x0 > 590}
            self.assertNotEqual(left_colors, right_colors)
            for value in ("250", "125"):
                pair = next(rect for rect in output[0].search_for("37-39 + 41-43")
                            if rect.y0 > 730 and (
                                rect.x0 < 590 if value == "250" else rect.x0 > 590
                            ))
                number = next(rect for rect in output[0].search_for(value)
                              if rect.y0 > 730 and abs(rect.y0 - pair.y0) < 1
                              and rect.x0 > pair.x1)
                self.assertLess(number.x0 - pair.x1, 25)

    def test_ranked_workloads_include_isolated_bays_and_respect_accommodation(self):
        from app import _top_bay_workloads

        rows = [
            {"bay": "09-11", "containers": 0, "moves": 0},
            {"bay": "13-15", "containers": 150, "moves": 140},
            {"bay": "17-19", "containers": 200, "moves": 180},
            {"bay": "21-23", "containers": 0, "moves": 0},
            {"bay": "49-51", "containers": 0, "moves": 0},
            {"bay": "53-55", "containers": 400, "moves": 390},
            {"bay": "57-59", "containers": 0, "moves": 0},
            {"bay": "61-63", "containers": 100, "moves": 90},
            {"bay": "65-67", "containers": None, "moves": None},
        ]
        boundary = ("53-55", "57-59")
        for key, isolated, paired in (
            ("containers", 400, 350), ("moves", 390, 320)
        ):
            with self.subTest(key=key):
                result = _top_bay_workloads(rows, key, boundary)
                self.assertEqual(result[:2], [
                    {"bays": "53-55", "value": isolated, "start": 53},
                    {"bays": "13-15 + 17-19", "value": paired, "start": 13},
                ])
                self.assertNotIn("61-63", [item["bays"] for item in result])
                self.assertTrue(all("49-51" not in item["bays"] for item in result))
                self.assertTrue(all("57-59" not in item["bays"] for item in result))

        active_across_boundary = [
            {"bay": "53-55", "containers": 100},
            {"bay": "57-59", "containers": 200},
        ]
        self.assertEqual(
            _top_bay_workloads(active_across_boundary, "containers", boundary),
            [
                {"bays": "57-59", "value": 200, "start": 57},
                {"bays": "53-55", "value": 100, "start": 53},
            ],
        )
        self.assertEqual(
            _top_bay_workloads(active_across_boundary, "containers"),
            [{"bays": "53-55 + 57-59", "value": 300, "start": 53}],
        )

    def test_workload_ranking_excludes_totals_at_or_below_fifty(self):
        from app import _top_bay_workloads

        rows = [
            {"bay": "01-03", "containers": 25, "moves": 25},
            {"bay": "05-07", "containers": 25, "moves": 26},
            {"bay": "09-11", "containers": 0, "moves": 0},
            {"bay": "13-15", "containers": 50, "moves": 51},
            {"bay": "17-19", "containers": 0, "moves": 0},
            {"bay": "21-23", "containers": 51, "moves": 50},
            {"bay": "25-27", "containers": 0, "moves": 0},
        ]
        self.assertEqual(
            _top_bay_workloads(rows, "containers"),
            [{"bays": "21-23", "value": 51, "start": 21}],
        )
        self.assertEqual(
            _top_bay_workloads(rows, "moves"),
            [
                {"bays": "01-03 + 05-07", "value": 51, "start": 1},
                {"bays": "13-15", "value": 51, "start": 13},
            ],
        )
        self.assertEqual(_top_bay_workloads(rows[:1], "containers"), [])

    def test_workload_pairs_do_not_overlap_and_choose_highest_total(self):
        from app import _top_bay_workloads

        rows = [
            {"bay": "37-39", "containers": 100, "moves": 20},
            {"bay": "41-43", "containers": 200, "moves": 100},
            {"bay": "45-47", "containers": 90, "moves": 150},
            {"bay": "49-51", "containers": 80, "moves": 20},
            {"bay": "53-55", "containers": 0, "moves": 0},
        ]
        self.assertEqual(
            _top_bay_workloads(rows, "containers"),
            [
                {"bays": "37-39 + 41-43", "value": 300, "start": 37},
                {"bays": "45-47 + 49-51", "value": 170, "start": 45},
            ],
        )
        self.assertEqual(
            _top_bay_workloads(rows, "moves"),
            [{"bays": "41-43 + 45-47", "value": 250, "start": 41}],
        )

    def test_standalone_40ft_bays_in_accommodation_and_workloads(self):
        from app import (
            _accommodation_boundaries, _maximum_simultaneous_cranes,
            _top_bay_workloads, combined_pdf,
        )

        bays = ["41-43", "45-47", "50", "53-55", "57-59", "62"]
        boundaries = _accommodation_boundaries(bays)
        self.assertIn(("45-47", "50"), boundaries)
        self.assertIn(("50", "53-55"), boundaries)
        self.assertIn(("57-59", "62"), boundaries)
        self.assertNotIn(("45-47", "53-55"), boundaries)
        rows = [
            {"bay": bay, "containers": count, "moves": count}
            for bay, count in zip(bays, (0, 60, 70, 0, 0, 0))
        ]
        boundary = ("45-47", "50")
        self.assertEqual(len(_maximum_simultaneous_cranes(rows)), 1)
        self.assertEqual(len(_maximum_simultaneous_cranes(rows, accommodation=boundary)), 2)
        self.assertEqual(
            _top_bay_workloads(rows, "containers", boundary),
            [
                {"bays": "50", "value": 70, "start": 50},
                {"bays": "45-47", "value": 60, "start": 45},
            ],
        )
        self.assertEqual(
            _top_bay_workloads(rows, "containers"),
            [{"bays": "45-47 + 50", "value": 130, "start": 45}],
        )
        self.assertEqual(
            len(_maximum_simultaneous_cranes([
                {"bay": "50", "containers": 60},
                {"bay": "57-59", "containers": 60},
            ])),
            2,
        )

        grouped = summarize_slots([
            BaySlot(45, 1, 10, "under_deck", "HBT"),
            BaySlot(50, 1, 82, "on_deck", "HBT"),
            BaySlot(53, 1, 10, "under_deck", "HBT"),
        ])
        grouped["45-47"]["under_deck"]["containers"] = 60
        grouped["50"]["on_deck"]["containers"] = 70
        grouped["53-55"]["under_deck"]["containers"] = 0
        analysis = {"grouped": grouped, "totals": summarize_totals(grouped)}
        with pymupdf.open(
            stream=combined_pdf(analysis, None, boundary), filetype="pdf"
        ) as output:
            page = output[0]
            low = page.search_for("45-47", clip=pymupdf.Rect(0, 288, 1032, 322))[0]
            high = page.search_for("50", clip=pymupdf.Rect(0, 288, 1032, 322))[0]
            marker = next(
                drawing["rect"] for drawing in page.get_drawings()
                if drawing["rect"].height == 272 and drawing["rect"].width == 6
            )
            self.assertLess(high.x1, marker.x0)
            self.assertLess(marker.x1, low.x0)
            self.assertEqual(
                page.get_text(clip=pymupdf.Rect(55, 670, 1135, 697)).split()[-1], "2"
            )
            self.assertIn("50 : 70", page.get_text())
            self.assertIn("45-47 : 60", page.get_text())
            self.assertNotIn("45-47 + 50", page.get_text())

    def test_accommodation_separates_cranes_and_is_drawn_between_bays(self):
        from app import _maximum_simultaneous_cranes, combined_pdf

        grouped = summarize_slots([
            BaySlot(57, 1, 10, "under_deck", "HBT"),
            BaySlot(61, 1, 10, "under_deck", "HBT"),
        ])
        for decks in grouped.values():
            decks["under_deck"]["containers"] = 51
            decks["under_deck"]["moves_20ft"] = 51
        analysis = {"grouped": grouped, "totals": summarize_totals(grouped)}
        rows = [
            {"bay": "57-59", "containers": 51},
            {"bay": "61-63", "containers": 51},
        ]
        boundary = ("57-59", "61-63")
        self.assertEqual(len(_maximum_simultaneous_cranes(rows)), 1)
        self.assertEqual(len(_maximum_simultaneous_cranes(rows, accommodation=boundary)), 2)

        with pymupdf.open(
            stream=combined_pdf(analysis, None, boundary), filetype="pdf"
        ) as output:
            page = output[0]
            crane_summary = page.get_text(clip=pymupdf.Rect(55, 670, 1135, 697))
            self.assertIn("2", crane_summary)
            self.assertIn("מבנה מגורים", page.get_text())
            low = page.search_for("57-59", clip=pymupdf.Rect(0, 288, 1032, 322))[0]
            high = page.search_for("61-63", clip=pymupdf.Rect(0, 288, 1032, 322))[0]
            markers = [
                drawing["rect"] for drawing in page.get_drawings()
                if drawing["rect"].height == 272 and drawing["rect"].width == 6
            ]
            self.assertEqual(len(markers), 1)
            self.assertLess(high.x1, markers[0].x0)
            self.assertLess(markers[0].x1, low.x0)

        with self.assertRaisesRegex(ValueError, "מחסנים סמוכים"):
            combined_pdf(analysis, None, ("01-03", "61-63"))

    def test_accommodation_at_page_boundary_is_shown_on_both_pages(self):
        from app import combined_pdf

        slots = [BaySlot(bay, 1, 10, "under_deck", "HBT")
                 for bay in range(1, 78, 4)]
        grouped = summarize_slots(slots)
        analysis = {"grouped": grouped, "totals": summarize_totals(grouped)}
        with pymupdf.open(
            stream=combined_pdf(analysis, None, ("69-71", "73-75")), filetype="pdf"
        ) as output:
            self.assertEqual(len(output), 2)
            for page in output:
                self.assertIn("מבנה מגורים", page.get_text())
                markers = [
                    drawing["rect"] for drawing in page.get_drawings()
                    if drawing["rect"].height == 272 and drawing["rect"].width == 6
                ]
                self.assertEqual(len(markers), 1)

    def test_loading_empty_detection_uses_green_fill_not_marker_code(self):
        from app import _green_empty_container_counts

        doc = pymupdf.open()
        page = doc.new_page(width=100, height=100)
        cells = [
            (10, 10, 20, 20),
            (30, 10, 40, 20),
            (50, 10, 60, 20),
            (70, 10, 80, 20),
        ]
        for cell in cells[:3]:
            page.draw_rect(cell, color=None, fill=(0, 0.39216, 0))
        page.draw_rect(cells[3], color=None, fill=(0, 0, 1))

        slots = [
            BaySlot(1, 1, 10, "under_deck", "HBT"),
            BaySlot(3, 1, 10, "under_deck", "+"),
            BaySlot(5, 2, 10, "under_deck"),
            BaySlot(9, 3, 10, "under_deck", "SAD"),
        ]
        slot_by_cell = dict(zip(cells, slots))
        headers = [{"bay": bay, "x": index * 20, "y": 10}
                   for index, bay in enumerate((1, 3, 5, 9))]
        loading = {
            "raw": doc.tobytes(),
            "headers": [headers],
            "slots": slots,
        }

        with (
            patch("app._grid_cells", return_value=cells),
            patch("app._red_deck_lines", return_value=[]),
            patch("app._tier_axis_labels", return_value=[]),
            patch("app._axis_labels", return_value=[]),
            patch(
                "app._assign_cell",
                side_effect=lambda cell, *_args: slot_by_cell[tuple(cell)],
            ),
        ):
            counts = _green_empty_container_counts(loading)

        self.assertEqual(counts, {"01-03": 1, "05-07": 1})

    def test_combined_pdf_shows_loading_empties_without_double_counting(self):
        from app import combined_pdf, combined_rows

        def make_analysis(slots):
            grouped = summarize_slots(slots)
            return {
                "slots": slots,
                "grouped": grouped,
                "totals": summarize_totals(grouped),
            }

        discharge = make_analysis([
            BaySlot(1, 1, 10, "under_deck", "HBT"),
        ])
        loading = make_analysis([
            BaySlot(1, 1, 10, "under_deck", "SAD"),
            BaySlot(3, 1, 10, "under_deck", "SAD"),
        ])

        with patch("app._green_empty_container_counts", return_value={"01-03": 2}):
            row = combined_rows(discharge, loading)[0]
            self.assertEqual(row["empty_loading"], 2)
            self.assertEqual(row["containers"], 3)

            with pymupdf.open(
                stream=combined_pdf(discharge, loading), filetype="pdf"
            ) as output:
                page = output[0]
                self.assertIn("מכולות ריקות", page.get_text())
                self.assertEqual(
                    page.get_textbox(pymupdf.Rect(977, 465, 1028, 488)).strip(),
                    "2",
                )
                self.assertEqual(
                    page.get_textbox(pymupdf.Rect(930, 156, 1120, 198)).strip(),
                    "3",
                )

    def test_combined_pdf_shows_outbound_and_inbound_restows_in_bay_and_totals(self):
        from app import combined_pdf, combined_rows

        def make_analysis(restows):
            slots = [BaySlot(1, 1, 10, "under_deck", "HBT")]
            grouped = summarize_slots(slots)
            return {
                "grouped": grouped,
                "totals": summarize_totals(grouped),
                "restows": restows,
            }

        discharge = make_analysis({
            "01-03": {"restows": 2, "restow_moves": 1},
        })
        loading = make_analysis({
            "01-03": {"restows": 3, "restow_moves": 2},
        })

        row = combined_rows(discharge, loading)[0]
        self.assertEqual(row["discharge"], 1)
        self.assertEqual(row["loading"], 1)
        self.assertEqual(row["restows_discharge"], 2)
        self.assertEqual(row["restows_loading"], 3)
        self.assertEqual(row["containers"], 7)

        with pymupdf.open(
            stream=combined_pdf(discharge, loading), filetype="pdf"
        ) as output:
            page = output[0]
            text = page.get_text()
            self.assertIn("עיתוקים החוצה", text)
            self.assertIn("עיתוקים פנימה", text)
            self.assertNotIn("פריקה כולל", text)
            self.assertNotIn("טעינה כולל", text)
            self.assertEqual(
                page.get_textbox(pymupdf.Rect(977, 329, 1028, 352)).strip(),
                "1",
            )
            self.assertEqual(
                page.get_textbox(pymupdf.Rect(977, 363, 1028, 386)).strip(),
                "1",
            )
            self.assertEqual(
                page.get_textbox(pymupdf.Rect(930, 156, 1120, 198)).strip(),
                "7",
            )
            self.assertEqual(
                page.get_textbox(pymupdf.Rect(977, 397, 1028, 420)).strip(),
                "2",
            )
            self.assertEqual(
                page.get_textbox(pymupdf.Rect(977, 431, 1028, 454)).strip(),
                "3",
            )

    def test_combined_pdf_includes_all_groups_when_multiple_pages_needed(self):
        from app import combined_pdf

        slots = [BaySlot(bay, 1, 10, "under_deck", "HBT")
                 for bay in range(1, 78, 4)]
        grouped = summarize_slots(slots)
        analysis = {"grouped": grouped, "totals": summarize_totals(grouped)}
        with pymupdf.open(stream=combined_pdf(analysis, analysis), filetype="pdf") as output:
            self.assertEqual(len(output), 2)
            text = "".join(page.get_text() for page in output)
            first_summary = output[0].get_text(clip=pymupdf.Rect(100, 120, 1150, 200))
            second_summary = output[1].get_text(clip=pymupdf.Rect(200, 120, 1150, 200))
            self.assertIn("סה״כ מכולות כולל עיתוקים", first_summary)
            self.assertIn("סה״כ תנועות משני הקבצים", first_summary)
            self.assertIn("עיתוקים החוצה", first_summary)
            self.assertIn("עיתוקים פנימה", first_summary)
            self.assertEqual(second_summary.strip(), "")
            for page in output:
                self.assertEqual(
                    page.get_text(clip=pymupdf.Rect(220, 585, 1150, 663)).strip(), ""
                )
            for group in grouped:
                self.assertIn(group, text)
            self.assertIn("01-03", output[0].get_text())
            self.assertIn("05-07", output[0].get_text())
            self.assertNotIn("77-79", output[0].get_text())
            self.assertIn("77-79", output[1].get_text())
            self.assertTrue(all(
                rect.y0 > 700 for rect in output[1].search_for("01-03")
            ))
            self.assertLess(
                output[0].search_for("05-07")[0].x1,
                output[0].search_for("01-03")[0].x0,
            )
            self.assertLess(
                output[1].search_for("77-79")[0].x1,
                output[1].search_for("73-75")[0].x0,
            )
            for heading in (
                "כמות מקסימלית של מנופים",
                "מחסנים או צמדים עם הכי הרבה מכולות",
                "מחסנים או צמדים עם הכי הרבה תנועות",
            ):
                self.assertEqual(output[0].get_text().count(heading), 1)
                self.assertNotIn(heading, output[1].get_text())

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
