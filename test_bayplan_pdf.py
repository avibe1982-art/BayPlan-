import unittest

import pymupdf

from bayplan_pdf import (
    _axis_labels,
    _containing_cell,
    _grid_cells,
    collect_bay_headers,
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

    def test_marker_must_be_inside_a_grid_cell(self):
        cell = (10, 20, 24, 34)

        self.assertEqual(_containing_cell([cell], 17, 27), cell)
        self.assertIsNone(_containing_cell([cell], 25, 27))


if __name__ == "__main__":
    unittest.main()
