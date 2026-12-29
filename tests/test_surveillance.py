"""NSE's warnings: which stocks get one, how serious it is, and never losing one by accident."""

import shutil
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from core import net, paths, surveillance

HEADER = ("ScripCode,Symbol,Nse Exclusive,Status,Series,GSM,Long_Term_Additional_Surveillance_Measure (Long Term ASM),"
          "Unsolicited_SMS,Insolvency_Resolution_Process(IRP),Short_Term_Additional_Surveillance_Measure (Short Term ASM),Default")
LONG = "Long Term Additional Surveillance Measure (LTASM) - Stage {}"
SHORT = "Short Term Additional Surveillance Measure (STASM) - Stage {}"


def daily_file(**marks):
    """``RCOM="irp 0"``. In NSE's file 100 means that there is no mark."""
    lines = [HEADER, "NA,OTHER,N,A,EQ,0,1,100,0,1,100"]              # real lists are never empty
    for symbol in ("RELIANCE", "RCOM", "HEG", "STLTECH", "BNAGROCHEM", *marks):
        cells = {"gsm": 100, "long": 100, "irp": 100, "short": 100}
        cells.update([marks[symbol].split()] if symbol in marks else [])
        lines.append(f"NA,{symbol},N,A,EQ,{cells['gsm']},{cells['long']},100,{cells['irp']},{cells['short']},100")
    return "\n".join(lines).encode()


def asm(long=(), short=()):
    def rows(stocks, words):
        return [{"symbol": s, "survCode": "x", "survDesc": words.format(stage), "asmTime": "25-Dec-2026"} for s, stage in stocks]
    return {"longterm": {"data": rows([("OTHER", "I"), *long], LONG)}, "shortterm": {"data": rows(short, SHORT)}}


def gsm(symbol, code="GSM - 0 (99)", words="Shortlisted under Graded Surveillance Measure"):
    return {"symbol": symbol, "gsmStage": "0", "survCode": code, "survDesc": words}


class SurveillanceTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(paths.set_data_root, paths.data())
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        paths.set_data_root(folder)
        series = {"RELIANCE": "EQ", "RCOM": "BE", "HEGAM": "EQ", "STLTECH": "BE", "ANSALAPI": "BZ", "BNAGROCHEM": "EQ"}
        paths.write_json(paths.data("universe.json"), {
            "stocks": {s: {"symbol": s, "active": True, "series": kind} for s, kind in series.items()},
            "renames": [["HEG", "HEGAM", "2026-09-22"]]})
        self.file, self.asm, self.gsm = daily_file(), asm(), [gsm("OTHER")]
        self.asked = []
        for target, fake in (("core.net.get", self.answer_file), ("core.net.nse_json", self.answer_page),
                             ("core.universe.MIN_STOCKS", 3), ("core.paths.now_ist", lambda: self.now)):
            patch = mock.patch(target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def answer_file(self, url, **_):
        self.asked.append(url.rsplit("/", 1)[1])
        content = self.file(url) if callable(self.file) else self.file
        if isinstance(content, Exception):
            raise content
        return SimpleNamespace(status_code=200 if content else 404, content=content or b"")

    def answer_page(self, url, **_):
        self.asked.append(url.rsplit("/", 1)[1])
        page = self.asm if "ASM" in url else self.gsm
        if isinstance(page, Exception):
            raise page
        return page

    def load(self, when="2026-12-27T12:00", force=True):
        self.now = datetime.fromisoformat(when).replace(tzinfo=paths.IST)
        return surveillance.refresh(force)

    def codes(self, symbol):
        return [f["code"] for f in surveillance.flags(symbol)]


class Warnings(SurveillanceTest):
    def test_an_insolvent_company_the_pages_leave_out_is_found(self):
        # Real case: RCOM is marked in the daily file, but on neither of the two pages.
        self.file = daily_file(RCOM="irp 0")
        self.load()
        [insolvent, delivery] = surveillance.flags("RCOM")
        self.assertEqual((insolvent["code"], insolvent["level"]), ("IBC", "block"))
        self.assertIn("insolvency", insolvent["text"])
        self.assertEqual((delivery["code"], delivery["level"]), ("BE", "info"))
        self.assertEqual(surveillance.flags("RELIANCE"), [])

    def test_insolvency_on_the_gsm_page_counts_too(self):
        self.gsm = [gsm("RELIANCE", "IBC - Receipt & GSM 0 (62)", "Insolvency and Bankruptcy Code (IBC) - Receipt of "
                                                                 "Disclosure or Recommenced scrip and GSM stage 0")]
        self.load()
        self.assertEqual(self.codes("RELIANCE"), ["IBC", "GSM"])

    def test_every_list_blocks_except_delivery_only(self):
        self.asm = asm(long=[("STLTECH", "IV")], short=[("RELIANCE", "II")])
        self.gsm = [gsm("BNAGROCHEM", "GSM - II (2)", "Graded Surveillance Measure - Stage II")]
        self.load()
        levels = {f["code"]: f["level"] for s in ("STLTECH", "RELIANCE", "BNAGROCHEM", "ANSALAPI") for f in surveillance.flags(s)}
        self.assertEqual(levels, {"ASM_LONG": "block", "ASM_SHORT": "block", "GSM": "block", "BZ": "block", "BE": "info"})
        text = surveillance.flags("STLTECH")[0]["text"]
        self.assertEqual(text, "NSE is watching this stock closely because of unusual price moves (long-term watch list, step 4 of 4).")
        self.assertIn("step 2 of 2", surveillance.flags("RELIANCE")[0]["text"])

    def test_the_pages_are_newer_than_the_file(self):
        self.file = daily_file(RELIANCE="long 1", HEG="gsm 0")
        self.asm, self.gsm = asm(long=[("STLTECH", "I")]), [gsm("BNAGROCHEM")]
        got = self.load()
        self.assertEqual((self.codes("RELIANCE"), self.codes("HEGAM")), ([], []))
        self.assertEqual((self.codes("STLTECH"), self.codes("BNAGROCHEM")), (["ASM_LONG", "BE"], ["GSM"]))
        self.assertEqual(got["counts"], {"IBC": 1, "GSM": 1, "ASM_LONG": 2, "ASM_SHORT": 0})

    def test_a_stock_listed_twice_takes_the_higher_step(self):
        self.asm = asm(long=[("BNAGROCHEM", "III"), ("BNAGROCHEM", "I")])
        self.load()
        self.assertIn("step 3 of 4", surveillance.flags("BNAGROCHEM")[0]["text"])

    def test_a_renamed_stock_keeps_its_warning(self):
        self.file = daily_file(HEG="irp 1")
        self.load()
        self.assertEqual((self.codes("HEGAM"), self.codes("heg.ns")), (["IBC"], ["IBC"]))

    def test_since_is_the_day_the_mark_was_first_seen(self):
        self.asm = asm(long=[("RELIANCE", "I")])
        self.load("2026-12-22T12:00")
        self.assertIsNone(surveillance.flags("RELIANCE")[0]["since"])          # maybe there for months
        self.asm = asm(long=[("RELIANCE", "II"), ("BNAGROCHEM", "I")])
        self.load("2026-12-23T12:00")
        self.asm = asm(long=[("RELIANCE", "II"), ("BNAGROCHEM", "II")])
        self.load("2026-12-24T12:00")
        self.assertEqual([surveillance.flags(s)[0]["since"] for s in ("RELIANCE", "BNAGROCHEM")], [None, "2026-12-23"])
        self.asm = asm()
        self.load("2026-12-25T12:00")
        self.assertEqual(self.codes("BNAGROCHEM"), [])
        self.asm = asm(long=[("BNAGROCHEM", "I")])
        self.load("2026-12-26T12:00")
        self.assertEqual(surveillance.flags("BNAGROCHEM")[0]["since"], "2026-12-26")


class NothingIsLost(SurveillanceTest):
    def test_until_every_list_was_loaded_nothing_counts_as_checked(self):
        self.assertIsNone(surveillance.checked_at())
        self.assertEqual(self.codes("ANSALAPI"), ["BZ"])                       # known from the stock list itself
        self.file = net.Unavailable("NSE answered 500", 500)                   # the pages miss half the insolvent ones
        got = self.load()
        self.assertEqual((got["checked_at"], surveillance.checked_at()), (None, None))
        self.assertIn("insolvent", got["note"])
        self.file = daily_file()
        self.assertIsNotNone(self.load()["checked_at"])
        self.assertIsNotNone(surveillance.checked_at())

    def test_the_file_alone_is_enough(self):
        self.asm = self.gsm = net.Blocked("no")
        self.file = daily_file(RELIANCE="short 1", HEG="gsm 2", STLTECH="long 4")
        got = self.load()
        self.assertIsNotNone(got["checked_at"])
        self.assertTrue(got["stale"])
        self.assertEqual((self.codes("RELIANCE"), self.codes("HEGAM"), self.codes("STLTECH")),
                         (["ASM_SHORT"], ["GSM"], ["ASM_LONG", "BE"]))

    def test_a_failed_download_never_makes_a_stock_look_safe(self):
        self.file, self.asm = daily_file(RCOM="irp 0"), asm(short=[("RELIANCE", "I")])
        first = self.load("2026-12-22T12:00")
        self.file = net.Blocked("no", 403)
        self.asm = asm()
        self.load("2026-12-23T12:00")
        self.assertEqual((self.codes("RCOM"), self.codes("RELIANCE")), (["IBC", "BE"], []))   # only the page was read
        self.asm, self.gsm = asm(short=[("RELIANCE", "I")]), [gsm("HEG")]
        second = self.load("2026-12-24T12:00")
        self.file = net.Unavailable("no internet")
        self.asked.clear()
        last = self.load("2026-12-26T12:00")
        self.assertEqual(len(self.asked), 1)                                   # the pages are not even tried
        self.assertEqual((self.codes("RCOM"), self.codes("RELIANCE"), self.codes("HEGAM")), (["IBC", "BE"], ["ASM_SHORT"], ["GSM"]))
        self.assertEqual((last["checked_at"], last["stale"]), (second["checked_at"], True))
        self.assertLess(first["checked_at"], last["checked_at"])

    def test_strange_answers_are_not_believed(self):
        self.file, self.asm, self.gsm = daily_file(RCOM="irp 0"), asm(long=[("RELIANCE", "I")]), [gsm("HEG")]
        self.load("2026-12-22T12:00")
        nobody = b"\n".join([HEADER.encode(), *(b"NA,S%d,N,A,EQ,100,100,100,100,100,100" % i for i in range(9))])
        empty = {"longterm": {"data": []}, "shortterm": {"data": []}}
        for file, asm_page, gsm_page in ((b"<html>Access denied</html>", {}, []), (b"Symbol,GSM\nA,0\nB,0\nC,0", [], {}),
                                         (b"", {"longterm": [], "shortterm": []}, ["x"]), (HEADER.encode(), None, None),
                                         (nobody, empty, [])):
            self.file, self.asm, self.gsm = file, asm_page, gsm_page
            self.assertTrue(self.load("2026-12-23T12:00")["stale"])
            self.assertEqual((self.codes("RCOM"), self.codes("RELIANCE"), self.codes("HEGAM")),
                             (["IBC", "BE"], ["ASM_LONG"], ["GSM"]))

    def test_the_newest_file_is_looked_for_backwards(self):
        # Thursday evening: today's file is not out yet, and the page for it does not exist.
        self.file = lambda url: daily_file(RCOM="irp 0") if "231226" in url else None
        got = self.load("2026-12-24T19:10")
        self.assertEqual(self.asked[:2], ["REG1_IND241226.csv", "REG1_IND231226.csv"])
        self.assertEqual((got["file_date"], self.codes("RCOM")), ("2026-12-23", ["IBC", "BE"]))
        self.asked.clear()
        self.load("2026-12-28T10:00")                                          # skips the weekend and Christmas
        self.assertEqual(self.asked[:2], ["REG1_IND241226.csv", "REG1_IND231226.csv"])

    def test_nse_is_asked_every_12_hours(self):
        self.load("2026-12-22T08:00", force=False)
        self.load("2026-12-22T19:59", force=False)
        self.assertEqual(len(self.asked), 3)
        self.load("2026-12-22T20:01", force=False)
        self.assertEqual(len(self.asked), 6)


if __name__ == "__main__":
    unittest.main()
