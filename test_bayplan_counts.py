import unittest

from bayplan_counts import BaySlot, summarize_slots, summarize_totals, work_bay_label


class WorkBayCountTests(unittest.TestCase):
    def test_bay_numbers_are_grouped_as_work_bays(self):
        self.assertEqual(work_bay_label(13), "13-15")
        self.assertEqual(work_bay_label(15), "13-15")
        self.assertEqual(work_bay_label(17), "17-19")

    def test_standalone_bay_is_labeled_on_its_own(self):
        self.assertEqual(work_bay_label(38), "38")

    def test_code_markers_in_parallel_slots_are_a_twin_move(self):
        grouped = summarize_slots(
            [
                BaySlot(13, 8, 2, "under_deck", "HBT"),
                BaySlot(15, 8, 2, "under_deck", "HBT"),
            ]
        )
        totals = grouped["13-15"]["under_deck"]
        self.assertEqual(totals["containers"], 2)
        self.assertEqual(totals["moves_20ft"], 1)
        self.assertEqual(totals["twin_moves"], 1)

    def test_different_loading_codes_in_parallel_slots_are_a_twin_move(self):
        grouped = summarize_slots(
            [
                BaySlot(13, 8, 2, "under_deck", "ANR"),
                BaySlot(15, 8, 2, "under_deck", "RTM"),
            ]
        )
        totals = grouped["13-15"]["under_deck"]
        self.assertEqual(totals["containers"], 2)
        self.assertEqual(totals["moves_20ft"], 1)
        self.assertEqual(totals["twin_moves"], 1)

    def test_twenty_twins_and_110_forty_foot_moves_total_150_containers(self):
        slots = []
        for index in range(20):
            row = index % 16 + 1
            tier = 2 + (index // 16) * 2
            slots.extend(
                [
                    BaySlot(33, row, tier, "under_deck", "ANR"),
                    BaySlot(35, row, tier, "under_deck", "RTM"),
                ]
            )
        for index in range(110):
            row = index % 16 + 1
            tier = 6 + (index // 16) * 2
            slots.extend(
                [
                    BaySlot(33, row, tier, "under_deck", "DMT"),
                    BaySlot(35, row, tier, "under_deck", "+"),
                ]
            )

        totals = summarize_totals(summarize_slots(slots))
        self.assertEqual(totals["containers"], 150)
        self.assertEqual(totals["moves_40ft"], 110)
        self.assertEqual(totals["twin_moves"], 20)
        self.assertEqual(totals["total_moves"], 130)

    def test_standalone_even_bay_counts_one_40ft_move_per_code(self):
        grouped = summarize_slots(
            [
                BaySlot(38, 8, 2, "under_deck", "ANR"),
                BaySlot(38, 8, 4, "under_deck", "RTM"),
            ]
        )
        totals = grouped["38"]["on_deck"]
        self.assertEqual(totals["containers"], 2)
        self.assertEqual(totals["containers_40ft"], 2)
        self.assertEqual(totals["moves_40ft"], 2)
        self.assertEqual(totals["twin_moves"], 0)
        self.assertEqual(grouped["38"]["under_deck"]["containers"], 0)

    def test_code_opposite_plus_is_one_40ft_container_and_move(self):
        grouped = summarize_slots(
            [
                BaySlot(13, 8, 2, "under_deck", "HBT"),
                BaySlot(15, 8, 2, "under_deck", "+"),
            ]
        )
        totals = grouped["13-15"]["under_deck"]
        self.assertEqual(totals["containers"], 1)
        self.assertEqual(totals["containers_40ft"], 1)
        self.assertEqual(totals["moves_40ft"], 1)
        self.assertEqual(totals["moves_20ft"], 0)

    def test_existing_empty_slot_is_not_a_balcony(self):
        grouped = summarize_slots(
            [
                BaySlot(13, 8, 2, "under_deck", "HBT"),
                BaySlot(15, 8, 2, "under_deck"),
            ]
        )
        totals = grouped["13-15"]["under_deck"]
        self.assertEqual(totals["containers"], 1)
        self.assertEqual(totals["moves_20ft"], 1)
        self.assertEqual(totals["balconies"], 0)

    def test_missing_parallel_slot_is_a_balcony(self):
        grouped = summarize_slots([BaySlot(13, 4, 14, "under_deck", "HBT")])
        totals = grouped["13-15"]["under_deck"]
        self.assertEqual(totals["containers"], 1)
        self.assertEqual(totals["moves_20ft"], 1)
        self.assertEqual(totals["balconies"], 1)

    def test_only_occupied_structurally_unpaired_slots_are_balconies(self):
        grouped = summarize_slots(
            [
                BaySlot(3, 1, 10, "under_deck", "DMT"),
                BaySlot(7, 4, 10, "under_deck", "LEH"),
                BaySlot(3, 2, 10, "under_deck"),
                BaySlot(3, 3, 10, "under_deck", "DMT"),
                BaySlot(1, 3, 10, "under_deck"),
                BaySlot(3, 4, 10, "under_deck", "DMT"),
                BaySlot(1, 4, 10, "under_deck", "+"),
            ]
        )

        self.assertEqual(summarize_totals(grouped)["balconies"], 2)

    def test_missing_parallel_slot_requires_a_three_letter_code_for_balcony(self):
        for marker in ("ER", "GOAA"):
            with self.subTest(marker=marker):
                grouped = summarize_slots(
                    [BaySlot(13, 4, 14, "under_deck", marker)]
                )
                totals = grouped["13-15"]["under_deck"]
                self.assertEqual(totals["containers"], 1)
                self.assertEqual(totals["balconies"], 0)

    def test_deck_totals_roll_up_without_double_counting_twins(self):
        grouped = summarize_slots(
            [
                BaySlot(13, 8, 2, "under_deck", "HBT"),
                BaySlot(15, 8, 2, "under_deck", "HBT"),
                BaySlot(13, 4, 14, "on_deck", "HBT"),
            ]
        )
        totals = summarize_totals(grouped)
        self.assertEqual(totals["containers"], 3)
        self.assertEqual(totals["moves_20ft"], 2)
        self.assertEqual(totals["twin_moves"], 1)
        self.assertEqual(totals["total_moves"], 2)


if __name__ == "__main__":
    unittest.main()
