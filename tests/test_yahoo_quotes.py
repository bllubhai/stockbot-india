"""Asking Yahoo when it can't be reached: the right words, and no endless waiting."""

import unittest
from unittest import mock

from yfinance.data import YfData

from core import yahoo
from core.net import Blocked, Unavailable


class NoInternet(unittest.TestCase):
    def test_it_is_not_called_too_many_requests_and_the_wait_is_short(self):
        waited = []

        def hangs(self, url, params=None, timeout=30, **more):
            waited.append(timeout)
            raise TimeoutError("timed out")

        with mock.patch.object(YfData, "get", hangs), mock.patch.object(yahoo.time, "sleep"), \
                mock.patch.object(yahoo, "wait_turn"):
            with self.assertRaises(Unavailable) as caught:
                yahoo.quotes(["ABC"], timeout=5)
        self.assertNotIsInstance(caught.exception, Blocked)
        self.assertEqual(waited, [5, 5])


if __name__ == "__main__":
    unittest.main()
