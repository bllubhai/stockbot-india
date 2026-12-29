import unittest

from core import plain_names


class PlainNames(unittest.TestCase):
    def test_archive_names_become_everyday_words(self):
        self.assertEqual(plain_names.industry("Banks - Regional"), "Bank")
        self.assertEqual(plain_names.sector("Consumer Cyclical"), "Cars, clothes and leisure")

    def test_other_names_only_lose_their_capitals_and_signs(self):
        self.assertEqual(plain_names.industry("Farm & Heavy Construction Machinery"), "Farm and heavy construction machinery")
        self.assertEqual(plain_names.industry("REIT - Office"), "REIT: office")

    def test_an_unknown_business_stays_unknown(self):
        self.assertIsNone(plain_names.industry(None))
        self.assertIsNone(plain_names.sector(""))
        self.assertEqual(plain_names.sector("Something New"), "Something New")


if __name__ == "__main__":
    unittest.main()
