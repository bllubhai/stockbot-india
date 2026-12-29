"""
KEEP, WATCH or SELL. What has to be right: every reason in the rule works at exactly its
number, nothing that is only missing ever becomes a SELL, and the words are calm and true.
"""

import unittest
from datetime import datetime
from unittest import mock

from core import paths, rules, sell_rules

TODAY = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)
IBC = {"code": "IBC", "level": "block", "text": "This company is in insolvency.", "since": None}
GSM = {"code": "GSM", "level": "block", "text": "It is on NSE's strictest watch list.", "since": None}
BZ = {"code": "BZ", "level": "block", "text": "The company broke NSE's rules.", "since": None}
ASM = {"code": "ASM_LONG", "level": "block", "text": "NSE is watching this stock closely because of unusual price moves (step 1 of 4).", "since": None}
BE = {"code": "BE", "level": "info", "text": "Delivery only: you can't buy and sell it on the same day.", "since": None}


def position(price=110.0, paid=100.0, **more):
    """10 shares bought in June, up 10% unless told otherwise."""
    return {"symbol": "TCS", "name": "Tcs Limited", "qty": 10, "price": price, "avg_price": paid, "avg_now_terms": paid, "weight_pct": 10.0,
            "stocks_owned": 10, "days_without_trade": 0, "left_nse": None, "falls": [], "doubts": [], "notes": [], "price_date": "2026-12-28",
            "lots": [{"symbol": "TCS", "on": "2026-06-01", "qty": 10, "price": paid, "snapshot": None}], **more}


def record(company=60.0, below=0, day="2026-12-28", **more):
    """A stock in a check. ``below``: days under its 200-day average, None when that is not known."""
    return {"symbol": "TCS", "price_date": day, "facts_date": day, "pillars": {"company": {"rank": company}}, "flags": [], "flags_checked": True,
            "above_200dma": None if below is None else below == 0, "days_below_200dma": below, "serious": [], "pledge": None, **more}


def earlier(company=60.0, day="2026-12-14", **more):
    """The older check, as core/my_stocks.py reads it from the saved record: ranks only."""
    return {"symbol": "TCS", "price_date": day, "pillars": {"company": {"rank": company}}, **more}


class SellRules(unittest.TestCase):
    def setUp(self):
        for target, fake in (("core.paths.now_ist", lambda: TODAY), ("core.prices.split_factor", lambda symbol, since: 1.0)):
            patch = mock.patch(target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def decide(self, owned=None, now=None, before=None, flags=()):
        """The answer, after checking what must be true for every answer."""
        got = sell_rules.decide(owned or position(), now, before, {"flags": list(flags)})
        self.assertEqual(set(got), {"answer", "code", "headline", "why", "sell_if", "urgent", "checked_on", "tax"})
        self.assertIn(got["answer"], ("KEEP", "WATCH", "SELL"))
        texts = [got["headline"], *got["why"], *got["sell_if"], *([got["tax"]["note"]] if got["tax"] else [])]
        self.assertTrue(got["headline"] and got["sell_if"])
        for text in texts:
            self.assertRegex(text, r"[.!?]$")
            self.assertNotRegex(text, r"None|nan|\{|  |200dma|DMA|₹-|--")
        self.assertEqual(len(texts), len(set(texts)), "the same sentence twice")
        return got

    def says(self, *args, **kw):
        got = self.decide(*args, **kw)
        return got["answer"], got["code"]


class Selling(SellRules):
    def test_danger(self):
        for flag in (IBC, GSM, BZ):
            with self.subTest(flag["code"]):
                got = self.decide(now=record(95), before=earlier(95), flags=[flag])
                self.assertEqual((got["answer"], got["code"], got["urgent"]), ("SELL", "DANGER", True))
                self.assertIn(flag["text"], got["why"])
        got = self.decide(now=record(95, serious=["It did not pay a loan or interest on time (12 Dec 2026)."]), before=earlier(95))
        self.assertEqual((got["answer"], got["code"], got["urgent"]), ("SELL", "DANGER", True))
        self.assertIn("It did not pay a loan", got["why"][0])
        self.assertIn("can get one wrong", got["sell_if"][0], "a machine read that filing")

    def test_danger_is_told_even_when_the_company_was_never_checked(self):
        self.assertEqual(self.says(flags=[IBC]), ("SELL", "DANGER"))

    def test_a_stock_nobody_trades_any_more(self):
        self.assertEqual(self.says(position(days_without_trade=29, price_date="2026-11-29"), record(), earlier()), ("KEEP", "OK"))
        got = self.decide(position(days_without_trade=30, price_date="2026-11-28"), record(), earlier())
        self.assertEqual((got["answer"], got["code"], got["urgent"]), ("SELL", "DANGER", True))
        self.assertEqual(got["headline"], "Nobody has traded it on NSE since 28 November 2026. Ask your broker if you can still sell it.")
        self.assertIn("when it is traded again", got["sell_if"][0])

    def test_a_stock_that_left_nse(self):
        got = self.decide(position(left_nse="2026-11-20", days_without_trade=40, price_date="2026-11-18"), record(), earlier())
        self.assertEqual((got["answer"], got["code"]), ("SELL", "DANGER"))
        self.assertEqual(len(got["why"]), 1, "that it is not traded any more follows from that")
        self.assertIn("If it merged into another company", got["sell_if"][0])

    def test_a_weak_business_in_two_checks(self):
        self.assertEqual(self.says(now=record(20), before=earlier(20)), ("SELL", "WEAKER"))
        self.assertEqual(self.says(now=record(20.1), before=earlier(20)), ("KEEP", "OK"))
        self.assertEqual(self.says(now=record(20), before=earlier(20.1)), ("WATCH", "WEAK_ONCE"))
        got = self.decide(now=record(14.9), before=earlier(12.2))
        self.assertFalse(got["urgent"])
        self.assertEqual(got["why"], ["As a business it beats only 14 of 100 similar companies. On 14 December 2026 it was 12."])
        self.assertIn("not a proven one", " ".join(got["sell_if"]))

    def test_what_it_was_when_it_was_bought(self):
        owned = position()
        owned["lots"][0]["snapshot"] = {"verdict": "BUY", "pillars": {"company": {"rank": 86.2}}}
        self.assertIn("When you bought it, it was 86.", self.decide(owned, record(14), earlier(12))["why"][0])

    def test_two_checks_must_be_a_week_apart(self):
        self.assertEqual(self.says(now=record(10), before=earlier(10, "2026-12-22")), ("WATCH", "WEAK_ONCE"))
        self.assertEqual(self.says(now=record(10), before=earlier(10, "2026-12-21")), ("SELL", "WEAKER"))

    def test_a_weak_business_whose_price_stays_down(self):
        self.assertEqual(self.says(now=record(39.9, 60), before=earlier(39.9)), ("SELL", "BROKEN"))
        self.assertEqual(self.says(now=record(39.9, 59), before=earlier(39.9)), ("WATCH", "BELOW_AVERAGE"))
        self.assertEqual(self.says(now=record(40, 60), before=earlier(39.9)), ("WATCH", "BELOW_AVERAGE"))
        self.assertEqual(self.says(now=record(39.9, 60), before=earlier(40)), ("WATCH", "BELOW_AVERAGE"))
        self.assertEqual(self.says(now=record(39.9, None), before=earlier(39.9)), ("KEEP", "OK"))

    def test_a_big_loss_that_is_not_recovering(self):
        self.assertEqual(self.says(position(65.0), record(60, 5), earlier()), ("SELL", "BIG_LOSS"))
        self.assertEqual(self.says(position(65.1), record(60, 5), earlier()), ("WATCH", "LOSS"))
        got = self.decide(position(65.0), record(60, 0), earlier())
        self.assertEqual((got["answer"], got["code"]), ("WATCH", "LOSS"))
        self.assertIn("so it is recovering", got["why"][0])
        got = self.decide(position(30.0), record(60, None), earlier())
        self.assertEqual((got["answer"], got["code"]), ("WATCH", "LOSS"), "too new for a 200-day average, so the rule cannot judge it")
        self.assertIn("StockBot can't tell if it is recovering", got["why"][0])

    def test_a_big_loss_is_told_honestly(self):
        got = self.decide(position(62.0), record(60, 90), earlier())
        self.assertEqual(got["why"], ["You paid ₹100 for one share. Now it is ₹62.00, 38% less. It is still below the average of its last 200 trading days."])
        self.assertFalse(got["urgent"])
        told = " ".join(got["sell_if"])
        for part in ("above ₹65.00", "still beats 60 of 100", "limits damage", "does not make you richer", "lost 39% instead of 69%", "3 in 10", "mistake"):
            self.assertIn(part, told)

    def test_the_test_only_speaks_for_the_limit_it_was_made_with(self):
        changed = {**rules.section("sell"), "big_loss_pct": 30}
        with mock.patch.object(rules, "section", lambda key: dict(changed)):
            got = self.decide(position(69.0), record(60, 90), earlier())
        self.assertEqual(got["code"], "BIG_LOSS")
        self.assertNotIn("3 in 10", " ".join(got["sell_if"]))

    def test_all_reasons_are_told_and_the_worst_one_leads(self):
        got = self.decide(position(50.0), record(10, 90), earlier(12), [ASM, IBC])
        self.assertEqual((got["code"], got["urgent"], len(got["why"])), ("DANGER", True, 4))
        self.assertIn("insolvency", got["why"][0])
        self.assertIn("beats only 10 of 100", got["why"][1])
        self.assertIn("50% less", got["why"][2])
        self.assertEqual(got["why"][3], ASM["text"])


class NeverFromMissingData(SellRules):
    def test_a_stock_that_was_never_checked(self):
        got = self.decide()
        self.assertEqual((got["answer"], got["code"], got["checked_on"]), ("KEEP", "NOT_CHECKED", None))
        self.assertIn("has not checked this company yet", got["headline"])
        self.assertEqual(self.says(position(40.0)), ("WATCH", "LOSS"), "without a check nobody knows if it is below its average")

    def test_the_newest_check_has_no_answer(self):
        """The last answer stays, with its date."""
        got = self.decide(now=record(None, 100), before=earlier(15))
        self.assertEqual((got["answer"], got["code"], got["checked_on"]), ("WATCH", "WEAK_ONCE", "2026-12-14"))
        self.assertIn("The newest check found too few facts about it. On 14 December 2026 it beat only 15 of 100", got["why"][0])
        got = self.decide(now=record(None), before=earlier(70))
        self.assertEqual((got["answer"], got["checked_on"]), ("KEEP", "2026-12-14"))
        self.assertIn("too few facts", got["headline"])
        got = self.decide(now=record(None))
        self.assertEqual((got["answer"], got["checked_on"]), ("KEEP", None))
        self.assertIn("could not check the business itself", got["headline"])

    def test_nothing_but_gaps(self):
        empty = {"symbol": "TCS"}
        for now in (None, empty, {**empty, "pillars": {}, "flags": None, "pledge": {}, "serious": None, "price_date": None}):
            for before in (None, empty, {**empty, "pillars": {"company": None}}):
                for owned in (position(None), position(None, None), {"symbol": "TCS"}):
                    self.assertEqual(self.decide(owned, now, before)["answer"], "KEEP")

    def test_warning_lists_that_could_not_be_read_are_mentioned(self):
        got = self.decide(now=record(flags_checked=False), before=earlier())
        self.assertEqual(got["headline"], "StockBot found no reason to sell, but it could not check NSE's warning lists.")
        self.assertNotIn("It is on none of NSE's warning lists.", got["why"])

    def test_an_old_check_says_nothing_about_todays_price(self):
        """StockBot was not updated for weeks, but the page shows a live price."""
        for day, answer in (("2026-12-14", ("SELL", "BIG_LOSS")), ("2026-12-13", ("WATCH", "LOSS"))):
            self.assertEqual(self.says(position(60.0), record(60, 90, day), earlier(day="2026-12-01")), answer)
        self.assertEqual(self.says(position(), record(39, 90, "2026-12-13"), earlier(39, "2026-12-01")), ("KEEP", "OK"))
        self.assertEqual(self.says(position(), record(10, 90, "2026-12-13"), earlier(10, "2026-12-01")), ("SELL", "WEAKER"))

    def test_a_price_that_was_typed_wrongly(self):
        doubt = "You wrote ₹1,000 for one share, but on 1 June 2026 it traded between ₹99 and ₹101."
        got = self.decide(position(110.0, 1000.0, doubts=[doubt], avg_at_most=111.0), record(60, 90), earlier())
        self.assertEqual((got["answer"], got["code"], got["why"][0]), ("WATCH", "CHECK_PRICE", doubt))
        # The same while the price is above its average: "it is recovering" would be beside the point.
        got = self.decide(position(110.0, 1000.0, doubts=[doubt], avg_at_most=111.0), {**record(60, 90), "above_200dma": True}, earlier())
        self.assertEqual((got["answer"], got["code"]), ("WATCH", "CHECK_PRICE"))
        # Paid 120 or at most 111, and now 60: that is a big loss either way.
        self.assertEqual(self.says(position(60.0, 120.0, doubts=[doubt], avg_at_most=111.0), record(60, 90), earlier()), ("SELL", "BIG_LOSS"))

    def test_a_fall_nobody_can_explain(self):
        """It can be a demerger that NSE did not list. A person has to look first."""
        got = self.decide(position(60.0, falls=[{"date": "2026-09-24", "move_pct": -36.0}]), record(60, 90), earlier())
        self.assertEqual((got["answer"], got["code"]), ("WATCH", "CHECK_PRICE"))
        self.assertEqual(got["headline"], "The price fell 36% in one day, on 24 September 2026. Find out why before you decide.")
        # It fell from 100 to 64 that day and then to 40: that is a big loss without that day too.
        self.assertEqual(self.says(position(40.0, falls=[{"date": "2026-09-24", "move_pct": -36.0}]), record(60, 90), earlier()), ("SELL", "BIG_LOSS"))
        # A weak business stays a reason of its own.
        self.assertEqual(self.says(position(60.0, falls=[{"date": "2026-09-24", "move_pct": -36.0}]), record(10, 90), earlier(10)), ("SELL", "WEAKER"))

    def test_a_demerger_nobody_can_measure(self):
        note = {"text": "A part of this company became a separate one.", "counts": True}
        got = self.decide(position(40.0, avg_now_terms=None, notes=[note]), record(60, 90), earlier())
        self.assertEqual((got["answer"], got["code"]), ("WATCH", "BELOW_AVERAGE"))
        self.assertIn(note["text"], got["why"])
        self.assertNotIn("35%", " ".join(got["sell_if"]))


class Watching(SellRules):
    def test_every_reason_at_its_number(self):
        for name, args, answer in (
                ("weak once", (position(), record(20), earlier(21)), ("WATCH", "WEAK_ONCE")),
                ("weak, first check ever", (position(), record(20), None), ("WATCH", "WEAK_ONCE")),
                ("weak before, better now", (position(), record(21), earlier(5)), ("KEEP", "OK")),
                ("19 days below", (position(), record(60, 19), earlier()), ("KEEP", "OK")),
                ("20 days below", (position(), record(60, 20), earlier()), ("WATCH", "BELOW_AVERAGE")),
                ("200 days below", (position(), record(60, 200), earlier()), ("WATCH", "BELOW_AVERAGE")),
                ("down 19%", (position(81.0), record(), earlier()), ("KEEP", "OK")),
                ("down 20%", (position(80.0), record(), earlier()), ("WATCH", "LOSS")),
                ("25% pledged", (position(), record(pledge={"pledged_pct": 25.0}), earlier()), ("KEEP", "OK")),
                ("26% pledged", (position(), record(pledge={"pledged_pct": 26.0}), earlier()), ("WATCH", "PLEDGE")),
                ("pledge up 10", (position(), record(pledge={"pledged_pct": 15.0}), earlier(pledge={"pledged_pct": 5.0})), ("WATCH", "PLEDGE")),
                ("pledge up 9", (position(), record(pledge={"pledged_pct": 14.0}), earlier(pledge={"pledged_pct": 5.0})), ("KEEP", "OK")),
                ("20% of the money", (position(weight_pct=20.0), record(), earlier()), ("KEEP", "OK")),
                ("21% of the money", (position(weight_pct=21.0), record(), earlier()), ("WATCH", "TOO_MUCH"))):
            with self.subTest(name):
                got = self.decide(*args)
                self.assertEqual((got["answer"], got["code"]), answer)
                self.assertEqual((got["urgent"], got["tax"]), (False, None))

    def test_nse_is_watching(self):
        got = self.decide(now=record(90), before=earlier(90), flags=[ASM, BE])
        self.assertEqual((got["answer"], got["code"], got["why"]), ("WATCH", "NSE_WATCHES", [ASM["text"]]))
        self.assertEqual(self.says(now=record(90), before=earlier(90), flags=[BE]), ("KEEP", "OK"))

    def test_todays_warnings_replace_those_of_the_last_check(self):
        now = record(90, flags=[IBC])
        self.assertEqual(sell_rules.decide(position(), now, earlier(90), {"flags": []})["answer"], "KEEP")
        self.assertEqual(sell_rules.decide(position(), now, earlier(90), {})["answer"], "SELL")

    def test_the_first_few_stocks_are_always_a_big_part(self):
        """With one stock it is 100%. WATCH from the first day would mean nothing."""
        for owned, weight, answer in ((1, 100.0, "KEEP"), (4, 40.0, "KEEP"), (5, 21.0, "KEEP"), (6, 21.0, "WATCH")):
            with self.subTest(stocks=owned):
                self.assertEqual(self.says(position(stocks_owned=owned, weight_pct=weight), record(), earlier())[0], answer)

    def test_a_low_price_alone_is_called_no_reason_to_sell(self):
        for owned, now in ((position(75.0), record()), (position(), record(60, 40))):
            self.assertIn("That alone is no reason to sell.", self.decide(owned, now, earlier())["headline"])

    def test_no_text_says_that_a_limit_was_reached_when_it_was_not(self):
        got = self.decide(position(65.04), record(60, 90), earlier())
        self.assertEqual((got["answer"], got["headline"]), ("WATCH", "The price is down 34.9% since you bought it. That alone is no reason to sell."))
        self.assertIn("20.4% of all the money", self.decide(position(weight_pct=20.42), record(), earlier())["why"][0])

    def test_the_closest_way_to_a_sell_comes_first(self):
        self.assertIn("The price falls to ₹65.00, 35% below what you paid", self.decide(position(75.0), record(), earlier())["sell_if"][0])
        got = self.decide(now=record(60.9, 40), before=earlier())
        self.assertIn("60 trading days (40 so far)", got["sell_if"][0])
        self.assertIn("It beats 60 now.", got["sell_if"][1])
        self.assertEqual(len(got["sell_if"]), 4)


class Keeping(SellRules):
    def test_the_words_fit_the_company(self):
        for company, below, words in ((86, 0, "The company is strong and the price is holding up. Nothing to do."),
                                      (86, 5, "The company is strong. Nothing to do."), (55, 0, "The company is doing fine and the price is holding up. Nothing to do."),
                                      (30, 0, "The business is weaker than most, but not weak enough to sell. Nothing to do for now.")):
            self.assertEqual(self.decide(now=record(company, below), before=earlier(company))["headline"], words)

    def test_what_speaks_for_keeping_it(self):
        got = self.decide(now=record(86.4), before=earlier(80))
        self.assertEqual(got["why"], ["As a business it beats 86 of 100 similar companies.", "The price is above the average of its last 200 trading days.",
                                      "The price is up 10% since you bought it.", "It is on none of NSE's warning lists."])
        self.assertIn("The price is down 8% since you bought it. Ups and downs like that are normal.", self.decide(position(92.0), record(), earlier())["why"])
        self.assertIn("The price is about what you paid.", self.decide(position(100.0), record(), earlier())["why"])

    def test_a_split_is_explained_but_is_no_warning(self):
        notes = [{"text": "Bonus: 1 free share for every 1 held, on 1 June 2026. StockBot has counted that.", "counts": False}]
        self.assertIn(notes[0]["text"], self.decide(position(notes=notes), record(), earlier())["why"])
        self.assertNotIn(notes[0]["text"], self.decide(position(75.0, notes=notes), record(), earlier())["why"])
        notes[0]["counts"] = True
        got = self.decide(position(75.0, notes=notes), record(), earlier())
        self.assertIn("You paid the equivalent of ₹100 for one share, as explained below.", got["why"][0])
        self.assertEqual(got["why"][-1], notes[0]["text"])

    def test_when_the_company_was_checked(self):
        self.assertEqual(self.decide(now=record(), before=earlier())["checked_on"], "2026-12-28")
        # A stock without trades keeps an old price date, but its facts were read later.
        now = record(day="2026-12-18", facts_date="2026-12-24")
        self.assertEqual(self.decide(now=now, before=earlier(day="2026-12-01"))["checked_on"], "2026-12-24")


class TaxOfASale(SellRules):
    def owned(self, bought, price=200.0):
        return position(price, lots=[{"symbol": "TCS", "on": bought, "qty": 10, "price": 100.0}])

    def test_a_short_wait_can_lower_the_tax(self):
        """45 days is the limit: bought on 10 February 2026, long-term from the 11th of February 2027."""
        for bought, days in (("2026-02-10", 45), ("2026-01-10", 14), ("2025-12-28", 1)):
            note = self.decide(self.owned(bought), record(10), earlier(10))["tax"]["note"]
            self.assertIn(f"keep about ₹208 aside for tax. If you wait {days} more day{'s' if days > 1 else ''}, until", note)
            self.assertIn("it drops to nothing at the same price. But the price can fall by more than that while you wait.", note)
        self.assertNotIn("wait", self.decide(self.owned("2026-02-11"), record(10), earlier(10))["tax"]["note"])

    def test_nobody_is_told_to_wait_when_it_is_urgent(self):
        got = self.decide(self.owned("2026-01-10"), record(10), earlier(10), [IBC])
        self.assertEqual(got["tax"]["note"], "If you sell all of it now, keep about ₹208 aside for tax.")

    def test_a_loss(self):
        self.assertIn("at a loss, so there is no tax", self.decide(self.owned("2026-01-10", 50.0), record(10), earlier(10))["tax"]["note"])

    def test_without_a_price_there_is_no_estimate(self):
        self.assertIsNone(self.decide(position(None), record(10), earlier(10))["tax"])


if __name__ == "__main__":
    unittest.main()
