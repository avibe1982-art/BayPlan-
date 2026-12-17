import unittest

from bayplan_ship_preview import analyze_baplie, render_matrix


class BapliePreviewTests(unittest.TestCase):
    def test_counts_only_requested_loading_port_by_bay(self):
        data = (
            "UNH+1+BAPLIE:D:95B:UN:SMDG22'"
            "LOC+147+290610::5'LOC+9+ILHBT'EQD+CN+A+22G1+++5'"
            "LOC+147+310610::5'LOC+9+ILHBT'EQD+CN+B+22G1+++5'"
            "LOC+147+420302::5'LOC+9+ILASH'EQD+CN+C+45G1+++5'"
        )
        groups, totals = analyze_baplie(data.encode("ascii"))
        self.assertEqual(totals["containers"], 2)
        self.assertEqual(groups["29-31"]["under_deck"]["containers"], 2)
        self.assertNotIn("42", groups)

    def test_invalid_position_is_reported(self):
        data = (
            "UNH+1+BAPLIE:D:95B:UN:SMDG22'"
            "LOC+147+invalid'LOC+9+ILHBT'EQD+CN+A+22G1+++5'"
        )
        with self.assertRaises(ValueError):
            analyze_baplie(data.encode("ascii"))

    def test_missing_operation_is_unknown_and_edi_counts_are_shown(self):
        data = (
            "UNH+1+BAPLIE:D:95B:UN:SMDG22'"
            "LOC+147+420302::5'LOC+9+ILHBT'EQD+CN+A+45G1+++5'"
        )
        groups, _ = analyze_baplie(data.encode("ascii"))
        html = render_matrix(
            {}, groups, {}, {}, has_discharge=False,
            movements_available=False, empties_available=False,
        )
        self.assertIn('ship-value total ">1</div>', html)
        self.assertIn('ship-value moves ">—</div>', html)
        self.assertIn('ship-value empties ">—</div>', html)


if __name__ == "__main__":
    unittest.main()
