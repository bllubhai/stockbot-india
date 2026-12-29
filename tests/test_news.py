"""Headlines: recent, about this company, no price pages. A failure is never "no news"."""

import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import patch
from xml.sax.saxutils import escape

from core import net, news, paths


def story(title, days_old=1.0, source="The Economic Times"):
    at = datetime.now(timezone.utc) - timedelta(days=days_old)
    return (f"<item><title>{escape(title)} - {escape(source)}</title><link>https://news.google.com/rss/articles/{abs(hash(title))}</link>"
            f"<pubDate>{format_datetime(at, usegmt=True)}</pubDate><source url='https://example.com'>{escape(source)}</source></item>")


def feed(*items, status=200):
    xml = f"<?xml version='1.0' encoding='UTF-8'?><rss version='2.0'><channel><title>x</title>{''.join(items)}</channel></rss>"
    return SimpleNamespace(status_code=status, content=xml.encode())


class NewsCase(unittest.TestCase):
    LISTED = {}

    def setUp(self):
        paths.set_data_root(tempfile.mkdtemp())
        listed = patch("core.universe.all_stocks", return_value=self.LISTED)
        listed.start()
        self.addCleanup(listed.stop)

    def look(self, *items, symbol="OLECTRA", name="Olectra Greentech Limited", **more):
        with patch("core.net.get", return_value=feed(*items)) as self.get:
            return news.headlines(symbol, name, **more)

    def titles(self, *items, **more):
        return [h["title"] for h in self.look(*items, **more)]


class WhatIsShown(NewsCase):
    def test_a_story(self):
        found = self.look(story("Olectra Greentech bags ₹800 crore order for 700 electric buses"))
        self.assertEqual(found[0]["title"], "Olectra Greentech bags ₹800 crore order for 700 electric buses")
        self.assertEqual((found[0]["source"], found[0]["mood"]), ("The Economic Times", "good"))
        self.assertRegex(found[0]["date"], r"^\d{4}-\d\d-\d\d$")
        self.assertTrue(found[0]["url"].startswith("https://"))
        self.assertTrue(news.checked("OLECTRA"))

    def test_old_stories_are_not_news(self):
        self.assertEqual(self.titles(story("Olectra Greentech wins award", 31), story("Olectra Greentech profit falls", 5000), story("Olectra Greentech opens plant", 29)),
                         ["Olectra Greentech opens plant"])
        self.assertIn("when:30d", self.get.call_args.kwargs["params"]["q"])

    def test_newest_first(self):
        self.assertEqual(self.titles(story("Olectra Greentech one", 9), story("Olectra Greentech two", 2), story("Olectra Greentech three", 5)),
                         ["Olectra Greentech two", "Olectra Greentech three", "Olectra Greentech one"])

    def test_price_pages_tips_and_robots_are_left_out(self):
        self.assertEqual(self.titles(*[story(t) for t in (
            "Olectra Greentech Share Price - Live NSE: OLECTRA Stock Price & Chart", "Olectra Greentech Share Price", "Olectra Greentech Ltd Stock Price, News, Quote & History",
            "Olectra Greentech Limited Market Cap – NSE:OLECTRA", "Olectra Greentech Ltd – Share Price, Fundamentals & Ratios", "Olectra Greentech Ltd is Rated Strong Sell",
            "Six Stocks To Buy Today, Dec 24: Olectra Greentech, Titan", "OLECTRA Outlook for the Week", "JBM Auto vs Olectra Greentech: Which Electric Bus Stock Is Better for 2027?",
            "Olectra Greentech climbs Thursday, outperforms competitors")], story("Olectra Greentech gains", source="MarketsMojo")), [])

    def test_a_price_move_with_a_reason_is_news(self):
        self.assertEqual(len(self.titles(story("Olectra Greentech share price jumps 10% after Q2 results"))), 1)

    def test_the_same_story_from_two_papers_is_shown_once(self):
        self.assertEqual(len(self.look(story("Olectra Greentech bags ₹800 crore order to supply 700 electric buses to BMTC", 1),
                                       story("Olectra Greentech bags Rs 800 crore order to supply 700 electric buses", 1.2, "Mint"))), 1)

    def test_one_loud_day_does_not_push_out_the_month(self):
        loud = [story(f"Olectra Greentech {what}", 5) for what in ("bags giant order", "chief explains plans", "hires 500 workers", "opens Pune depot", "visits Delhi minister")]
        found = self.titles(*loud, story("Olectra Greentech results", 20))
        self.assertEqual(len(found), 4)
        self.assertIn("Olectra Greentech results", found)


class AboutThisCompany(NewsCase):
    LISTED = {"BANKINDIA": {"name": "Bank of India"}, "SBIN": {"name": "State Bank of India"}, "UNIONBANK": {"name": "Union Bank of India"},
              "VEDL": {"name": "Vedanta Limited"}, "VAML": {"name": "Vedanta Aluminium Metal Limited"}}

    def test_a_longer_name_is_another_company(self):
        self.assertEqual(self.titles(story("State Bank of India raises ₹10,000 crore"), story("Bank of India halts fund transfers"),
                                     symbol="BANKINDIA", name="Bank of India"), ["Bank of India halts fund transfers"])
        self.assertEqual(self.titles(story("Vedanta Aluminium buyback: shares gain"), story("Vedanta shares gain on Q2 results"),
                                     symbol="VEDL", name="Vedanta Limited"), ["Vedanta shares gain on Q2 results"])

    def test_a_single_word_needs_the_stock_market_beside_it(self):
        self.assertEqual(self.titles(story("ACC Women's U19 Asia Cup: Pakistan v India"), story("ACC gets tax demand of ₹5 crore"),
                                     symbol="ACC", name="ACC Limited"), ["ACC gets tax demand of ₹5 crore"])
        self.assertIn('"ACC Limited"', self.get.call_args.kwargs["params"]["q"])

    def test_ordinary_words_and_other_firms(self):
        self.assertEqual(self.titles(story("After decades of foreign reliance, India builds its own engine"), story("Reliance to buy 52% stake in Hathway"),
                                     story("Reliance Industries exports record volume"), symbol="RELIANCE", name="Reliance Industries Limited"),
                         ["Reliance to buy 52% stake in Hathway", "Reliance Industries exports record volume"])

    def test_names_with_signs(self):
        self.assertEqual(len(self.titles(story("Mahindra & Mahindra sales up 12%"), symbol="M&M", name="Mahindra & Mahindra Limited")), 1)
        self.assertEqual(self.titles(story("Something else"), symbol="A(B", name="A(B [Test] Limited"), [])


class Failing(NewsCase):
    def test_it_never_raises_and_says_nobody_looked(self):
        for trouble in (net.Blocked("no"), net.Unavailable("no")):
            with patch("core.net.get", side_effect=trouble):
                self.assertEqual(news.headlines("ACC", "ACC Limited"), [])
            self.assertIsNone(news.checked("ACC"))

    def test_a_refusal_that_looks_like_a_page_is_not_no_news(self):
        for answer in (SimpleNamespace(status_code=200, content=b"<html><body>Are you a robot?</body></html>"), feed(status=404)):
            with patch("core.net.get", return_value=answer):
                self.assertEqual(news.headlines("ACC", "ACC Limited"), [])
            self.assertIsNone(news.checked("ACC"))

    def test_no_news_is_an_answer(self):
        self.assertEqual(self.look(), [])
        self.assertTrue(news.checked("OLECTRA"))

    def test_saved_news_is_used_for_six_hours_and_when_google_fails(self):
        self.look(story("Olectra Greentech opens plant"))
        with patch("core.net.get", side_effect=AssertionError("asked again")):
            self.assertEqual(len(news.headlines("olectra.ns", "Olectra Greentech Limited")), 1)
        with patch("core.net.get", side_effect=net.Blocked("no")):
            self.assertEqual(len(news.headlines("OLECTRA", "Olectra Greentech Limited", max_age_hours=0)), 1)

    def test_a_damaged_file_is_loaded_again(self):
        with open(paths.market("news.json"), "w") as f:
            f.write("{half a fi")
        self.assertEqual(len(self.look(story("Olectra Greentech opens plant"))), 1)

    def test_many_at_once_lose_nothing(self):
        with patch("core.net.get", return_value=feed(story("Alpha Beta Limited shares rise"))):
            threads = [threading.Thread(target=news.headlines, args=(f"S{i}", "Alpha Beta Limited")) for i in range(12)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertTrue(all(news.checked(f"S{i}") for i in range(12)))


if __name__ == "__main__":
    unittest.main()
