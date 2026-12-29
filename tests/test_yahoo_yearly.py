"""Yearly accounts from Yahoo, with its habit of sending some series empty."""

import unittest
from unittest import mock

from core import net, yahoo


class Answer:
    def __init__(self, body, status=200):
        self.status_code, self.body = status, body

    def json(self):
        if self.body is None:
            raise ValueError("not json")
        return self.body


def series(kind, points, currency="INR"):
    values = [{"asOfDate": d, "currencyCode": currency, "reportedValue": {"raw": v, "fmt": "x"}} if d else None
              for d, v in points]
    return {"meta": {"type": [f"annual{kind}"]}} | ({f"annual{kind}": values} if points else {})


class Yearly(unittest.TestCase):
    def ask(self, *found, status=200, kinds=("TotalRevenue", "NetIncome")):
        with mock.patch.object(yahoo, "_get", return_value=Answer({"timeseries": {"result": list(found)}}, status)) as get:
            got = yahoo.yearly("tcs.ns", kinds)
        self.sent = get.call_args[0]
        return got

    def test_revenue_comes_from_its_twin_when_empty(self):
        got = self.ask(series("TotalRevenue", []), series("OperatingRevenue", [("2025-03-31", 90.0), ("2026-03-31", 100.0)]),
                       series("NetIncome", [("2026-03-31", 20.0)]))
        self.assertEqual(got["TotalRevenue"], {"2025-03-31": 90.0, "2026-03-31": 100.0})
        self.assertNotIn("OperatingRevenue", got)
        self.assertIn("annualOperatingRevenue", self.sent[1]["type"])
        self.assertTrue(self.sent[0].endswith("/TCS.NS"))

    def test_the_real_series_wins_over_the_twin(self):
        got = self.ask(series("TotalRevenue", [("2026-03-31", 101.0)]),
                       series("OperatingRevenue", [("2025-03-31", 90.0), ("2026-03-31", 100.0)]))
        self.assertEqual(got["TotalRevenue"], {"2025-03-31": 90.0, "2026-03-31": 101.0})

    def test_currency_and_holes(self):
        got = self.ask(series("NetIncome", [(None, None), ("2026-03-31", 3.0)], currency="USD"))
        self.assertEqual(got, {"NetIncome": {"2026-03-31": 3.0}, "currency": {"2026-03-31": "USD"}})

    def test_nothing_known(self):
        self.assertEqual(self.ask(series("TotalRevenue", [])), {})
        self.assertEqual(self.ask(status=404), {})

    def test_a_refusal_is_not_nothing(self):
        with self.assertRaises(net.Unavailable):
            self.ask(status=500)
        with mock.patch.object(yahoo, "_get", return_value=Answer(None)), self.assertRaises(net.Unavailable):
            yahoo.yearly("TCS", ("NetIncome",))


if __name__ == "__main__":
    unittest.main()
