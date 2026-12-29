"""New listings, renamed stocks, stocks that come and go, and NSE being away."""

import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from core import net, paths, universe

HEADER = "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE"
RELIANCE = ("RELIANCE", "Reliance Industries Limited", "EQ", "29-NOV-1995", "INE002A01018")
HEG = ("HEG", "HEG Limited", "EQ", "10-MAY-1995", "INE545A01024")
HEGAM = ("HEGAM", "HEG Advanced Materials Limited", "EQ", "10-MAY-1995", "INE545A01024")
STLTECH = ("STLTECH", "Sterlite Technologies Limited", "EQ", "03-AUG-2001", "INE089C01029")
MAHINDRA = ("M&M", "Mahindra & Mahindra Limited", "EQ", "03-JAN-1996", "INE101A01026")
HDFCBANK = ("HDFCBANK", "HDFC Bank Limited", "EQ", "08-NOV-1995", "INE040A01034")
CARLINDIA = ("CARLINDIA", "Carlsberg India Limited", "EQ", "24-DEC-2026", "INE2PJK01022")
USUAL = [RELIANCE, HEG, STLTECH, MAHINDRA, HDFCBANK]


def stock_list(*stocks):
    lines = [f"{s},{n},{series},{listed},10,1,{isin},10" for s, n, series, listed, isin in stocks]
    return "\n".join([HEADER, *lines]).encode()


def rename_list(*renames):
    # The real file has a header, and "renames" of a symbol to itself.
    return "\n".join(["NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE",
                      "Mitsu Chem Plast Limited,MITSU,MITSU,20-NOV-2026",
                      "Zydus Lifesciences Limited,CADILAHC,ZYDUSLIFE,07-MAR-2022",
                      *(f"Some Company,{old},{new},{day}" for old, new, day in renames)]).encode()


def nifty500(*stocks):
    lines = [f"{n},Capital Goods,{s},EQ,{isin}" for s, n, _, _, isin in stocks]
    return "\n".join(["Company Name,Industry,Symbol,Series,ISIN Code", *lines]).encode()


class UniverseTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(paths.set_data_root, paths.data())
        parent = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, parent)
        self.folder = parent + "/data"
        paths.set_data_root(self.folder)
        self.nse = {"EQUITY_L.csv": stock_list(*USUAL), "symbolchange.csv": rename_list(),
                    "ind_nifty500list.csv": nifty500(RELIANCE, STLTECH)}
        self.asked = []
        for target, fake in (("core.net.get", self.answer), ("core.universe.MIN_STOCKS", 3),
                             ("core.paths.now_ist", lambda: self.now)):
            patch = mock.patch(target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def answer(self, url, **_):
        name = url.rsplit("/", 1)[1]
        self.asked.append(name)
        content = self.nse[name]
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(status_code=200, content=content)

    def refresh(self, when, *stocks, force=False):
        self.now = datetime.fromisoformat(when).replace(tzinfo=paths.IST)
        if stocks:
            self.nse["EQUITY_L.csv"] = stock_list(*stocks)
        return universe.refresh(force)

    def symbols(self, records):
        return [r["symbol"] for r in records]


class NewListings(UniverseTest):
    def test_a_stock_listed_yesterday_appears_by_itself_with_its_date(self):
        self.refresh("2026-12-23T21:00")
        got = self.refresh("2026-12-25T10:00", *USUAL, CARLINDIA)
        self.assertEqual((got["added"], got["removed"], got["renamed"]), (["CARLINDIA"], [], []))
        self.assertEqual(got["count"], 6)
        self.assertIn("CARLINDIA", universe.scan_list())
        [new] = universe.recent_listings()
        self.assertEqual((new["symbol"], new["name"], new["listed_on"], new["days_listed"]),
                         ("CARLINDIA", "Carlsberg India Limited", "2026-12-24", 1))
        self.assertEqual(self.symbols(universe.added_since("2026-12-24")), ["CARLINDIA"])
        self.assertEqual(universe.added_since("2026-12-26"), [])

    def test_the_first_look_calls_nothing_new(self):
        got = self.refresh("2026-12-25T10:00", *USUAL, CARLINDIA)
        self.assertEqual((got["added"], got["count"], got["stale"], got["note"]), ([], 6, False, None))
        # but what NSE listed lately is still found by its date, and older stocks are not
        self.assertEqual(self.symbols(universe.added_since("2026-12-20")), ["CARLINDIA"])

    def test_a_stock_that_joins_late_counts_from_the_day_it_joined(self):
        self.refresh("2026-12-23T21:00")
        old = ("OLDCO", "Old Company Limited", "EQ", "01-JAN-2005", "INE999A01011")
        self.assertEqual(self.refresh("2026-12-25T10:00", *USUAL, old)["added"], ["OLDCO"])
        self.assertEqual(self.symbols(universe.added_since("2026-12-24")), ["OLDCO"])
        self.assertEqual(universe.recent_listings(), [])

    def test_a_stock_the_old_scans_knew_is_not_new_although_nse_dates_it_later(self):
        # Real case: scanned since 1 May 2026, "listed" on 30 November 2026.
        paths.append_jsonl(paths.data("scan_history.jsonl"), [
            {"scan_date": "2026-05-01T10:56:20", "ticker": "MAFATIND.NS", "price": 119.0},
            {"scan_date": "2026-08-12T10:00:00", "ticker": "MAFATIND.NS", "price": 120.0},
            {"scan_date": "2026-05-01T10:56:21", "ticker": "HEG.NS", "price": 700.0}])
        self.nse["symbolchange.csv"] = rename_list(("HEG", "HEGAM", "22-SEP-2026"))
        mafatlal = ("MAFATIND", "Mafatlal Industries Limited", "EQ", "30-NOV-2026", "INE270B01035")
        self.refresh("2026-12-27T20:00", RELIANCE, HEGAM, mafatlal, CARLINDIA)
        self.assertEqual(self.symbols(universe.added_since("2026-09-20")), ["CARLINDIA"])
        self.assertEqual(universe.get("MAFATIND")["listed_on"], "2026-05-01")
        self.assertEqual(universe.get("HEGAM")["first_seen"], "2026-05-01")
        self.assertEqual(universe.get("HEGAM")["listed_on"], "1995-05-10")

    def test_a_listing_date_that_moves_forward_does_not_make_a_stock_new(self):
        self.refresh("2026-12-23T21:00")
        moved = (*RELIANCE[:3], "15-FEB-2027", RELIANCE[4])
        self.assertEqual(self.refresh("2027-02-16T10:00", moved, *USUAL[1:])["added"], [])
        self.assertEqual(universe.recent_listings(), [])
        self.assertEqual(universe.get("RELIANCE")["listed_on"], "1995-11-29")

    def test_the_same_news_is_told_until_nse_is_asked_again(self):
        self.refresh("2026-12-23T21:00")
        self.refresh("2026-12-25T10:00", *USUAL, CARLINDIA)
        self.assertEqual(self.refresh("2026-12-25T10:05")["added"], ["CARLINDIA"])
        self.assertEqual(self.refresh("2026-12-26T10:00")["added"], [])

    def test_a_missing_or_strange_since_date_finds_nothing(self):
        self.refresh("2026-12-25T10:00", *USUAL, CARLINDIA)
        self.assertEqual([universe.added_since(d) for d in (None, "", "soon")], [[], [], []])


class RenamedStocks(UniverseTest):
    def test_same_isin_keeps_its_history_and_is_not_new(self):
        self.refresh("2026-09-20T10:00")
        got = self.refresh("2026-09-23T10:00", RELIANCE, HEGAM, STLTECH, MAHINDRA, HDFCBANK)
        self.assertEqual((got["renamed"], got["added"], got["removed"]), ([["HEG", "HEGAM"]], [], []))
        self.assertEqual(universe.get("HEGAM")["first_seen"], "2026-09-20")
        self.assertEqual(universe.added_since("2026-09-21"), [])
        # known although NSE's own rename list does not have it yet
        self.assertEqual(universe.resolve("heg.ns"), "HEGAM")
        self.assertEqual(universe.get("HEG")["name"], "HEG Advanced Materials Limited")
        self.assertEqual(universe.former_names("HEGAM"), ["HEG"])
        self.assertNotIn("HEG", universe.all_stocks())
        # and it stays known once NSE's list has it, without being told twice
        self.nse["symbolchange.csv"] = rename_list(("HEG", "HEGAM", "22-SEP-2026"))
        self.assertEqual(self.refresh("2026-09-24T10:00")["renamed"], [])
        self.assertEqual(universe.former_names("HEGAM"), ["HEG"])

    def test_a_new_isin_too_is_found_through_nses_rename_list(self):
        self.refresh("2026-09-20T10:00")
        self.nse["symbolchange.csv"] = rename_list(("HEG", "HEGAM", "22-SEP-2026"))
        split = (*HEGAM[:4], "INE545A01032")
        got = self.refresh("2026-09-23T10:00", RELIANCE, split, STLTECH, MAHINDRA, HDFCBANK)
        self.assertEqual((got["renamed"], got["added"], got["removed"]), ([["HEG", "HEGAM"]], [], []))

    def test_a_rename_that_was_missed_is_put_right_later(self):
        self.refresh("2026-09-20T10:00")
        self.nse["symbolchange.csv"] = net.Unavailable("down")
        split = (*HEGAM[:4], "INE545A01032")
        others = RELIANCE, split, STLTECH, MAHINDRA, HDFCBANK
        self.assertEqual(self.refresh("2026-09-23T10:00", *others)["added"], ["HEGAM"])
        self.nse["symbolchange.csv"] = rename_list(("HEG", "HEGAM", "22-SEP-2026"))
        self.assertEqual(self.refresh("2026-09-24T10:00", *others)["renamed"], [["HEG", "HEGAM"]])
        self.assertEqual(universe.get("HEGAM")["first_seen"], "2026-09-20")
        self.assertEqual(universe.added_since("2026-09-21"), [])

    def test_a_freed_symbol_given_to_a_new_company_keeps_the_two_apart(self):
        lal = ("LAL", "Lorenzini Apparels Limited", "EQ", "10-APR-2023", "INE740X01015")
        monteil = ("MONTEIL", "Monteil Limited", "EQ", "10-APR-2023", "INE740X01015")
        for listed in ("02-FEB-2027", "01-JAN-2012"):                       # the second came from another board
            paths.set_data_root(self.folder + listed)
            self.nse["symbolchange.csv"] = rename_list(("OLDLAL", "LAL", "01-JUN-2024"))
            self.refresh("2026-09-20T10:00", *USUAL, lal)
            self.nse["symbolchange.csv"] = rename_list(("OLDLAL", "LAL", "01-JUN-2024"), ("LAL", "MONTEIL", "27-NOV-2026"))
            got = self.refresh("2027-02-03T10:00", *USUAL, monteil, ("LAL", "Lal Foods Limited", "EQ", listed, "INE111A01011"))
            self.assertEqual((got["renamed"], got["added"], got["removed"]), ([["LAL", "MONTEIL"]], ["LAL"], []))
            self.assertEqual((universe.get("LAL")["name"], universe.get("LAL")["first_seen"]), ("Lal Foods Limited", "2027-02-03"))
            self.assertEqual(universe.get("MONTEIL")["first_seen"], "2026-09-20")
            self.assertEqual(universe.former_names("LAL"), [])
            self.assertEqual(universe.former_names("MONTEIL"), ["OLDLAL"])  # never the other company's prices

    def test_a_new_company_with_the_symbol_of_one_that_left_is_new(self):
        self.refresh("2026-09-20T10:00")
        self.refresh("2026-10-20T10:00", RELIANCE, STLTECH, MAHINDRA, HDFCBANK)
        new = ("HEG", "Happy Eggs Limited", "EQ", "02-FEB-2027", "INE111A01011")
        got = self.refresh("2027-02-03T10:00", RELIANCE, STLTECH, MAHINDRA, HDFCBANK, new)
        self.assertEqual((got["added"], got["returned"]), (["HEG"], []))
        self.assertEqual((universe.get("HEG")["first_seen"], universe.get("HEG")["listed_on"]), ("2027-02-03", "2027-02-02"))

    def test_a_symbol_taken_over_by_rename_does_not_mix_two_companies(self):
        self.refresh("2026-09-20T10:00")
        taken_over = ("STLTECH", "HEG Limited", "EQ", "10-MAY-1995", HEG[4])       # HEG now uses STLTECH's symbol
        self.refresh("2026-12-20T10:00", RELIANCE, taken_over, MAHINDRA, HDFCBANK)
        self.assertEqual((universe.get("HEG")["name"], universe.get("HEG")["symbol"]), ("HEG Limited", "STLTECH"))

    def test_chains_circles_and_renames_to_itself(self):
        self.nse["symbolchange.csv"] = rename_list(
            ("TELCO", "TATAMOTORS", "10-OCT-2003"), ("TATAMOTORS", "TMPV", "24-OCT-2025"),
            ("AAA", "BBB", "01-JAN-2015"), ("BBB", "AAA", "01-JAN-2018"),
            ("ONE", "TWO", "01-JAN-2010"), ("TWO", "SIX", "01-JAN-2015"), ("TWO", "TEN", "01-JAN-2020"))
        self.refresh("2026-12-25T10:00", *USUAL, ("TMPV", "Tata Motors PV Limited", "EQ", "22-JUL-1998", "INE155A01022"),
                     ("AAA", "Triple A Limited", "EQ", "01-JAN-2010", "INE333A01011"))
        self.assertEqual([universe.resolve(s) for s in ("TELCO", "tatamotors", "TMPV", "BBB", "AAA", "MITSU", "NOSUCH")],
                         ["TMPV", "TMPV", "TMPV", "AAA", "AAA", "MITSU", "NOSUCH"])
        # In 2020 TWO was another company's symbol, so ONE has nothing to do with TEN.
        self.assertEqual([universe.resolve("ONE"), universe.resolve("TWO")], ["SIX", "TEN"])
        self.assertEqual(universe.former_names("TMPV"), ["TATAMOTORS", "TELCO"])
        self.assertEqual(universe.former_names("AAA"), ["BBB"])
        self.assertIsNone(universe.get("NOSUCH"))


class ComingAndGoing(UniverseTest):
    def test_moving_between_series_is_never_vanishing(self):
        self.refresh("2026-12-20T10:00")
        for day, series, scanned in ((21, "BE", True), (22, "EQ", True), (23, "BZ", False), (24, "BE", True)):
            moved = (*STLTECH[:2], series, *STLTECH[3:])
            got = self.refresh(f"2026-12-{day}T11:00", RELIANCE, HEG, moved, MAHINDRA, HDFCBANK)
            self.assertEqual((got["added"], got["removed"], got["count"]), ([], [], 5))
            self.assertEqual(universe.get("STLTECH")["series"], series)
            self.assertEqual("STLTECH" in universe.scan_list(), scanned)

    def test_a_split_changes_the_isin_but_not_the_stock(self):
        self.refresh("2026-12-20T10:00")
        got = self.refresh("2026-12-22T10:00", (*RELIANCE[:4], "INE002A01026"), *USUAL[1:])
        self.assertEqual((got["added"], got["removed"], got["renamed"]), ([], [], []))
        self.assertEqual(universe.get("RELIANCE")["isin"], "INE002A01026")

    def test_a_stock_that_leaves_is_kept_and_not_new_when_it_returns(self):
        self.refresh("2026-12-20T10:00")
        got = self.refresh("2026-12-22T10:00", RELIANCE, STLTECH, MAHINDRA, HDFCBANK)
        self.assertEqual((got["removed"], got["count"]), (["HEG"], 4))
        gone = universe.get("HEG")
        self.assertEqual((gone["active"], gone["last_seen"]), (False, "2026-12-20"))
        self.assertNotIn("HEG", universe.scan_list())
        self.assertEqual(self.refresh("2026-12-23T10:00")["removed"], [])          # told once
        got = self.refresh("2026-12-24T10:00", *USUAL)
        self.assertEqual((got["returned"], got["added"]), (["HEG"], []))
        self.assertTrue(universe.get("HEG")["active"])
        self.assertEqual(universe.added_since("2026-12-21"), [])

    def test_a_new_stock_that_already_left_is_not_offered_as_new(self):
        self.refresh("2026-12-23T21:00")
        self.refresh("2026-12-25T10:00", *USUAL, CARLINDIA)
        self.refresh("2026-12-26T10:00", *USUAL)
        self.assertEqual((universe.recent_listings(), universe.added_since("2026-12-01")), ([], []))


class WhenNseIsAway(UniverseTest):
    def test_the_saved_list_is_used_however_old_it_is(self):
        self.refresh("2026-06-08T10:00")
        self.nse = {name: net.Unavailable("down") for name in self.nse}
        got = self.refresh("2026-12-27T10:00")
        self.assertEqual((got["count"], got["stale"], len(universe.scan_list())), (5, True, 5))
        self.assertIn("8 June 2026", got["note"])
        self.assertEqual(got["checked_at"][:10], "2026-06-08")

    def test_half_a_file_or_a_web_page_never_replaces_the_list(self):
        self.refresh("2026-12-20T10:00")
        for i, bad in enumerate((stock_list(RELIANCE, HEG, STLTECH), b"<!DOCTYPE html><html>Access denied</html>", b"")):
            self.nse["EQUITY_L.csv"] = bad
            got = self.refresh(f"2026-12-2{1 + i}T10:00")
            self.assertEqual((got["count"], got["removed"], got["stale"]), (5, [], True))
        self.assertTrue(universe.get("HDFCBANK")["active"])

    def test_nse_is_asked_every_12_hours_and_soon_again_after_a_failure(self):
        self.refresh("2026-12-20T10:00")
        self.asked.clear()
        self.refresh("2026-12-20T21:59")
        self.assertEqual(self.asked, [])
        self.nse["EQUITY_L.csv"] = net.Unavailable("down")
        self.refresh("2026-12-20T22:01")
        self.refresh("2026-12-20T22:05")
        self.assertEqual(self.asked, ["EQUITY_L.csv"])                 # not hammered
        self.nse["EQUITY_L.csv"] = stock_list(*USUAL, CARLINDIA)
        got = self.refresh("2026-12-20T22:12")
        self.assertEqual((got["added"], got["stale"], got["note"]), (["CARLINDIA"], False, None))
        self.asked.clear()
        self.refresh("2026-12-20T22:13", force=True)
        self.assertEqual(len(self.asked), 3)

    def test_two_pages_that_open_together_ask_nse_once(self):
        with ThreadPoolExecutor(8) as pages:
            got = list(pages.map(lambda _: self.refresh("2026-12-20T10:00")["count"], range(8)))
        self.assertEqual((got, len(self.asked)), ([5] * 8, 3))

    def test_losing_a_side_list_keeps_what_was_known(self):
        self.refresh("2026-12-20T10:00")
        self.nse["symbolchange.csv"] = self.nse["ind_nifty500list.csv"] = net.Blocked("no", 403)
        got = self.refresh("2026-12-22T10:00")
        self.assertFalse(got["stale"])
        self.assertEqual(got["note"], "Could not load the list of renamed stocks and the Nifty 500 list from NSE this time.")
        self.assertEqual(universe.resolve("CADILAHC"), "ZYDUSLIFE")
        stock = universe.get("RELIANCE")
        self.assertEqual((stock["nifty500"], stock["industry"]), (True, "Capital Goods"))
        self.assertFalse(universe.get("HEG")["nifty500"])

    def test_no_list_at_all_says_so_and_tries_again_at_once(self):
        self.nse["EQUITY_L.csv"] = net.Unavailable("down")
        got = self.refresh("2026-12-20T10:00")
        self.assertEqual((got["count"], got["checked_at"], got["stale"]), (0, None, True))
        self.assertIn("internet", got["note"])
        self.nse["EQUITY_L.csv"] = b"<!DOCTYPE html><html>Access denied</html>"
        self.assertIsNone(self.refresh("2026-12-20T10:00")["checked_at"])
        self.assertEqual((universe.scan_list(), universe.search("reliance"), universe.resolve("TCS")), ([], [], "TCS"))
        self.assertEqual(self.refresh("2026-12-20T10:01", *USUAL)["count"], 5)

    def test_a_damaged_file_is_loaded_again(self):
        self.refresh("2026-12-20T10:00")
        with open(paths.data("universe.json"), "w") as f:
            f.write('{"stocks": {"RELI')
        self.assertEqual(universe.all_stocks(), {})
        self.assertEqual(self.refresh("2026-12-20T10:01")["count"], 5)


class Questions(UniverseTest):
    def setUp(self):
        super().setUp()
        self.nse["symbolchange.csv"] = rename_list(("ZOMATO", "ETERNAL", "09-APR-2025"))
        self.others = [("HDFCLIFE", "HDFC Life Insurance Company Limited", "EQ", "17-NOV-2017", "INE795G01014"),
                       ("DRREDDY", "Dr. Reddy's Laboratories Limited", "EQ", "30-MAY-2003", "INE089A01031"),
                       ("RPOWER", "Reliance Power Limited", "BE", "11-FEB-2008", "INE614G01033"),
                       ("ETERNAL", "Eternal Limited", "EQ", "23-JUL-2021", "INE758T01015")]
        self.refresh("2026-12-25T10:00", *USUAL, *self.others)

    def found(self, text, **kw):
        return self.symbols(universe.search(text, **kw))

    def test_nothing_typed_can_break_the_search(self):
        for text in ("(", "[", "*", "\\", "+", "a(b", "?.*", "", "   ", "'", None):
            self.assertIsInstance(universe.search(text), list)
        self.assertEqual(self.found("(hdfc) bank"), ["HDFCBANK"])

    def test_the_best_match_comes_first(self):
        self.assertEqual(self.found("reliance"), ["RELIANCE", "RPOWER"])
        self.assertEqual(self.found("HDFC"), ["HDFCBANK", "HDFCLIFE"])
        self.assertEqual(self.found("hdfc", limit=1), ["HDFCBANK"])
        self.assertEqual(self.found("life hdfc"), ["HDFCLIFE"])
        self.assertEqual(self.found("m&m"), ["M&M"])
        self.assertEqual(self.found("dr reddy"), ["DRREDDY"])
        self.assertEqual(self.found("zomato"), ["ETERNAL"])            # by the symbol it had before
        self.assertEqual(self.found("nothing like it"), [])

    def test_changing_an_answer_does_not_change_the_list(self):
        universe.get("RELIANCE")["name"] = "x"
        universe.all_stocks()["RELIANCE"]["active"] = False
        universe.search("reliance")[0]["series"] = "BZ"
        stock = universe.get("RELIANCE")
        self.assertEqual((stock["name"], stock["active"], stock["series"]), ("Reliance Industries Limited", True, "EQ"))
        self.refresh("2026-12-26T10:00", *USUAL[1:], *self.others, ("RIL", *RELIANCE[1:]))
        universe.refresh()["renamed"][0].append("x")
        self.assertEqual(universe.refresh()["renamed"], [["RELIANCE", "RIL"]])

    def test_another_programs_update_is_noticed(self):
        self.assertIsNone(universe.get("CARLINDIA"))
        with open(paths.data("universe.json"), encoding="utf-8") as f:
            saved = json.load(f)
        saved["stocks"]["CARLINDIA"] = {**saved["stocks"]["RELIANCE"], "symbol": "CARLINDIA"}
        paths.write_json(paths.data("universe.json"), saved)
        self.assertEqual(universe.get("CARLINDIA")["symbol"], "CARLINDIA")


if __name__ == "__main__":
    unittest.main()
