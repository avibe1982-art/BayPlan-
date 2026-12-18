import unittest

import pymupdf

from bayplan_restows import Restow, parse_restow_pdf, summarize_restows


class RestowTests(unittest.TestCase):
    def test_parse_restow_list_and_preserve_position_digits(self):
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text(
            (30, 30),
            "Restow list\nPrevPosition Position POL POD Serial Number Type\n"
            "410502 070410 ILASH CNSAD CAIU3657536 22G1\n"
            "541394 660692 ESVLC CNSAD TCNU8771524 45G1",
        )

        entries = parse_restow_pdf(document.tobytes())

        self.assertEqual(entries, [
            Restow("410502", "070410", 20),
            Restow("541394", "660692", 40),
        ])

    def test_twinned_twenty_foot_restows_count_as_one_move(self):
        entries = [
            Restow("410502", "050502", 20),
            Restow("430502", "070502", 20),
            Restow("541394", "660692", 40),
        ]

        previous = summarize_restows(entries, "previous_position")
        final = summarize_restows(entries, "position")

        self.assertEqual(
            (previous["41-43"]["restows"], previous["41-43"]["restow_moves"],
             previous["41-43"]["restow_twins"]),
            (2, 1, 1),
        )
        self.assertEqual(
            (previous["54"]["restows"], previous["54"]["restow_moves_40ft"]),
            (1, 1),
        )
        self.assertEqual(
            (final["05-07"]["restows"], final["05-07"]["restow_moves"]),
            (2, 1),
        )
        self.assertEqual(
            (final["66"]["restows"], final["66"]["restow_moves_40ft"]),
            (1, 1),
        )

    def test_duplicate_previous_or_final_positions_are_rejected(self):
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text(
            (30, 30),
            "Restow list\n"
            "410502 070410 ILASH CNSAD CAIU3657536 22G1\n"
            "410502 070412 ILASH CNSAD JXJU3393657 22G1",
        )

        with self.assertRaisesRegex(ValueError, "כפול"):
            parse_restow_pdf(document.tobytes())

    def test_even_bay_restows_join_adjacent_bay_group_when_not_standalone(self):
        entries = [
            Restow("420184", "420188", 40),
            Restow("780184", "780186", 40),
        ]

        grouped = summarize_restows(entries, "position", {41, 43, 78})

        self.assertEqual(grouped["41-43"]["restows"], 1)
        self.assertEqual(grouped["78"]["restows"], 1)
        self.assertNotIn("42", grouped)


if __name__ == "__main__":
    unittest.main()
