import unittest

from bayplan_counts import BaySlot
from bayplan_empty_preview import count_green_containers


class EmptyContainerTests(unittest.TestCase):
    def test_green_forty_foot_pair_is_counted_once_from_either_half(self):
        slots = [
            BaySlot(21, 6, 88, "on_deck", "HFX"),
            BaySlot(23, 6, 88, "on_deck", "+"),
        ]
        code = (21, 6, 88, "on_deck")
        plus = (23, 6, 88, "on_deck")
        for green in ({code}, {plus}, {code, plus}):
            with self.subTest(green=green):
                self.assertEqual(count_green_containers(slots, green)["21-23"], 1)

    def test_twins_are_counted_individually_and_unmarked_slots_are_ignored(self):
        slots = [
            BaySlot(1, 2, 10, "under_deck", "HBT"),
            BaySlot(3, 2, 10, "under_deck", "HBT"),
            BaySlot(1, 3, 10, "under_deck"),
            BaySlot(50, 1, 82, "on_deck", "GOA"),
        ]
        green = {
            (1, 2, 10, "under_deck"),
            (3, 2, 10, "under_deck"),
            (1, 3, 10, "under_deck"),
            (50, 1, 82, "on_deck"),
        }
        counts = count_green_containers(slots, green)
        self.assertEqual(counts["01-03"], 2)
        self.assertEqual(counts["50"], 1)


if __name__ == "__main__":
    unittest.main()
