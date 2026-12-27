"""Run with: python -m unittest discover -s tests -v"""

import unittest
from plugins.episode_parser import read_season_episode


class TestEpisodeParser(unittest.TestCase):
    def test_season_and_episode_labels_are_independent(self):
        cases = {
            "Soul Land Season 02 Episode 23.mkv": ("02", "23"),
            "soul land season 02 episode 23.mp4": ("02", "23"),
            "Soul Land Season 02 EP23.mkv": ("02", "23"),
            "Soul Land Season 02 Ep 23.mkv": ("02", "23"),
            "Soul Land S02E23.mkv": ("02", "23"),
            "Soul Land s2e23 (1080p).mkv": ("02", "23"),
            "Soul Land S02 Ep 23.mkv": ("02", "23"),
            "Soul Land Season 2 E23.mkv": ("02", "23"),
            "Soul Land Season 02 £23.mkv": ("02", "23"),
            "Soul Land Season 02 £ 23.mkv": ("02", "23"),
            "Soul Land S2 episode_023.mkv": ("02", "023"),
            "Soul Land S2 EP: 23.mp4": ("02", "23"),
            "Soul Land S2 E-23.mkv": ("02", "23"),
            "Soul Land S02 EP.23.mkv": ("02", "23"),
            "Soul Land S02 Episode [23].mkv": ("02", "23"),
            "Soul_Land_Season_02_EP_23_1080p.mkv": ("02", "23"),
            "Soul Land Season 02 Episode 1234.mkv": ("02", "1234"),
            "Soul Land Ep 23.mkv": (None, "23"),
            "Soul Land E23.mkv": (None, "23"),
            "Soul Land £23.mkv": (None, "23"),
        }
        for filename, expected in cases.items():
            with self.subTest(filename=filename):
                self.assertEqual(read_season_episode(filename), expected)

    def test_unlabeled_numbers_are_not_mistaken_for_episodes(self):
        cases = {
            "Soul Land Season 02 1080p.mkv": ("02", None),
            "Soul Land Season 02 - 23.mkv": ("02", None),
            "Soul Land 1080p.mkv": (None, None),
            "Soul Land [2026] 4K.mkv": (None, None),
            "Soul Land Season 02 Episode.mkv": ("02", None),
        }
        for filename, expected in cases.items():
            with self.subTest(filename=filename):
                self.assertEqual(read_season_episode(filename), expected)


if __name__ == "__main__":
    unittest.main()
