import unittest

from agents.theme_selection import resolve_theme_selection


class ThemeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.options = ["Nature & Landscapes", "Culture & Heritage", "Food & Culinary"]

    def test_mix_all_returns_every_available_theme_and_overrides_individuals(self):
        themes, mode = resolve_theme_selection(
            self.options,
            ["Culture & Heritage"],
            mix_all=True,
        )
        self.assertEqual(themes, self.options)
        self.assertEqual(mode, "mix_all")

    def test_individual_selection_is_preserved(self):
        themes, mode = resolve_theme_selection(
            self.options,
            ["Food & Culinary", "Nature & Landscapes"],
        )
        self.assertEqual(themes, ["Food & Culinary", "Nature & Landscapes"])
        self.assertEqual(mode, "personalised")

    def test_unknown_and_duplicate_selections_are_removed(self):
        themes, mode = resolve_theme_selection(
            self.options,
            ["nature & landscapes", "Unknown", "Nature & Landscapes"],
        )
        self.assertEqual(themes, ["Nature & Landscapes"])
        self.assertEqual(mode, "personalised")

    def test_empty_selection_uses_balanced_mode(self):
        themes, mode = resolve_theme_selection(self.options, [])
        self.assertEqual(themes, [])
        self.assertEqual(mode, "balanced")

    def test_duplicate_available_options_are_deduplicated(self):
        themes, mode = resolve_theme_selection(
            ["Nature & Landscapes", "nature & landscapes", "Culture & Heritage"],
            mix_all=True,
        )
        self.assertEqual(themes, ["Nature & Landscapes", "Culture & Heritage"])
        self.assertEqual(mode, "mix_all")


if __name__ == "__main__":
    unittest.main()
