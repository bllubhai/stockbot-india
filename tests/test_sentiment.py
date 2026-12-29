"""Good, bad or neutral: finance words only, and trouble that is over is not trouble."""

import unittest

from core.sentiment import mood


class Mood(unittest.TestCase):
    def check(self, expected, *headlines, ignore=()):
        for text in headlines:
            with self.subTest(text):
                self.assertEqual(mood(text, ignore), expected)

    def test_price_pages_are_not_good_news(self):
        """The general word list called "share", "nifty" and "interest" happy words."""
        self.check("neutral", "ACC Share Price Today", "ACC SHARE PRICE - ICICI Direct", "Nifty 50: Reliance shares", "ABC Limited share value",
                   "ABC declares interest payment on securities", "ABC gross margin", "Top energy stock", "")

    def test_plain_good_and_bad(self):
        self.check("good", "Q4 profit beats estimates, shares surge 12%", "ABC bags ₹800 crore order", "ABC Q2 net profit rises 30%", "ABC hits 52-week high",
                   "Board approves share buyback", "ABC upgraded by CRISIL", "ABC raises FY27 guidance")
        self.check("bad", "Stock plunges after earnings miss and downgrade", "ABC net profit falls 30% in Q2", "ABC locked in lower circuit", "ABC slides 4%",
                   "Auditor resigns citing lack of information", "ABC cuts FY27 guidance", "Cyberattacks hit ABC amid rising threats", "ABC gets GST demand of ₹20 crore")

    def test_debt_and_losses_depend_on_their_direction(self):
        self.check("good", "ABC announces major debt reduction", "ABC net loss narrows to ₹20 crore", "ABC cuts its debt", "ABC turns profitable after years of losses")
        self.check("bad", "ABC struggles under rising debt", "ABC net loss widens to ₹200 crore", "Growth slows at ABC")

    def test_trouble_that_went_away(self):
        self.check("good", "NCLT dismisses insolvency petition against ABC", "Insolvency plea against ABC dismissed", "SEBI penalty on ABC set aside by SAT", "ABC gets clean chit")
        self.check("neutral", "Bank denies data breach", "Supreme Court withdraws its order in ABC arbitration case")
        self.assertNotEqual(mood("No fraud found in ABC audit"), "bad")

    def test_words_with_a_second_meaning(self):
        self.check("neutral", "ABC to invest up to ₹500 crore, sets up new plant", "ABC strikes deal with XYZ", "ABC fixes record date", "ABC start-up programme")

    def test_the_companys_own_name_does_not_count(self):
        self.check("good", "Gain Growth Q2 results")
        self.check("neutral", "Gain Growth Q2 results", ignore=("Gain", "Growth"))


if __name__ == "__main__":
    unittest.main()
