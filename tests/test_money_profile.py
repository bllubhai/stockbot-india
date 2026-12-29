"""The money questions: what the page sends is kept as it is, and what cannot be right is refused."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

from core import money_profile, paths, planner

NOW = datetime(2026, 12, 28, 20, 0, tzinfo=paths.IST)

# As web/static/js/pages/plan.js sends them: numbers, true or false, the value of a choice.
ANSWERS = {"spend": 12000, "steady": True, "emergency": 36000, "loans": 0, "now": 45000, "monthly": 5000,
           "goal": "house", "when": "2034-12-28", "feel": "more", "order_charge": 20}
OPTIONAL = ("monthly", "when", "order_charge")
TEXT = {q["id"]: q["text"] for q in money_profile.QUESTIONS}


class Case(unittest.TestCase):
    def setUp(self):
        folder, before = tempfile.mkdtemp(), paths.data()
        paths.set_data_root(folder)
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.addCleanup(paths.set_data_root, before)
        self.at(NOW)

    def at(self, moment):
        patch = mock.patch.object(paths, "now_ist", lambda: moment)
        patch.start()
        self.addCleanup(patch.stop)

    def one_problem(self, **changes):
        found = money_profile.problems({**ANSWERS, **changes})
        self.assertEqual(len(found), 1, found)
        self.assertRegex(found[0], r"[.?]$")
        return found[0]


class Questions(Case):
    def test_the_page_can_draw_every_one(self):
        ids = [q["id"] for q in money_profile.QUESTIONS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(len(ids), 10)
        self.assertNotIn("saved_at", ids)
        for q in money_profile.QUESTIONS:
            with self.subTest(q["id"]):
                self.assertIn(q["type"], ("money", "choice", "date", "yesno", "number"))
                self.assertTrue(q["text"].endswith("?") and q["help"].endswith("."))
                self.assertEqual("options" in q, q["type"] == "choice")
                for option in q.get("options", ()):
                    self.assertTrue(option["value"] and option["label"])

    def test_a_costly_loan_is_the_same_thing_in_the_question_and_in_the_plan(self):
        loans = next(q for q in money_profile.QUESTIONS if q["id"] == "loans")
        self.assertIn(f"above about {planner.LIMITS['costly_loan_pct']}% interest", loans["help"])

    def test_only_what_someone_may_not_know_can_be_skipped(self):
        self.assertEqual(tuple(q["id"] for q in money_profile.QUESTIONS if q.get("optional")), OPTIONAL)


class Checking(Case):
    def test_complete_answers_are_fine(self):
        self.assertEqual(money_profile.problems(ANSWERS), [])
        for option in ("sell", "wait", "more"):
            self.assertEqual(money_profile.problems({**ANSWERS, "feel": option}), [])

    def test_a_question_left_open_is_named(self):
        for missing in ({}, None, "", "  "):
            for id in TEXT.keys() - set(OPTIONAL):
                with self.subTest(id=id, missing=missing):
                    answers = {k: v for k, v in ANSWERS.items() if k != id}
                    if missing != {}:
                        answers[id] = missing
                    self.assertEqual(money_profile.problems(answers), [f"You still have to answer: {TEXT[id]}"])

    def test_all_problems_come_at_once_in_the_order_of_the_questions(self):
        found = money_profile.problems({"spend": -5, "now": "a lot", "when": "soon"})
        named = [next(id for id, text in TEXT.items() if text in sentence) for sentence in found]
        self.assertEqual(named, ["spend", "steady", "emergency", "loans", "now", "goal", "when", "feel"])
        found = money_profile.problems({**ANSWERS, "now": 0, "monthly": None, "when": None, "feel": None})
        self.assertEqual([sentence.split(" ")[0] for sentence in found], ["Write", "When", "You"])

    def test_amounts_as_people_write_them(self):
        for typed in ("45000", "₹45,000", " 45,000.00 ", 45000.0):
            self.assertEqual(money_profile.save({**ANSWERS, "now": typed})["now"], 45000)

    def test_amounts_that_cannot_be_right(self):
        for wrong in ("much", float("nan"), float("inf"), "nan", "1e999", True, [45000], {"a": 1}, -1, 10 ** 11, 10 ** 400):
            for id in ("emergency", "now", "monthly"):
                with self.subTest(id=id, wrong=wrong):
                    self.assertIn(TEXT[id], self.one_problem(**{id: wrong}))

    def test_nobody_lives_on_nothing(self):
        self.assertIn(TEXT["spend"], self.one_problem(spend=0))

    def test_a_broker_does_not_take_thousands_for_one_order(self):
        self.assertIn("check the zeros", self.one_problem(order_charge=2000))

    def test_choices_and_yes_or_no(self):
        for id, wrong in (("goal", "yacht"), ("goal", True), ("goal", ["house"]), ("feel", "SELL"), ("steady", "yes"), ("steady", 1)):
            with self.subTest(id=id, wrong=wrong):
                self.assertIn(TEXT[id], self.one_problem(**{id: wrong}))

    def test_only_money_that_should_just_grow_needs_no_day(self):
        self.assertEqual(money_profile.problems({**ANSWERS, "goal": "grow", "when": None}), [])
        self.assertIn("When will you need the money?", self.one_problem(when=None))

    def test_days_that_cannot_be_right(self):
        self.assertEqual(money_profile.problems({**ANSWERS, "when": "2026-12-29"}), [])
        for day, says in (("2026-12-28", "future"), ("2020-01-01", "future"), ("2206-06-30", "Check the year"),
                          ("next year", TEXT["when"]), ("2027-02-30", TEXT["when"]), (2035, TEXT["when"])):
            with self.subTest(day):
                self.assertIn(says, self.one_problem(when=day))

    def test_there_has_to_be_something_to_invest(self):
        self.assertIn("how much you can add every month", self.one_problem(now=0, monthly=None))
        self.assertEqual(money_profile.problems({**ANSWERS, "now": 0}), [])

    def test_something_else_than_answers(self):
        for wrong in (None, [], "text", 5):
            self.assertEqual(money_profile.problems(wrong), ["Answer the questions first."])


class Keeping(Case):
    def file(self):
        return paths.private("profile.json")

    def test_nothing_is_known_before_the_questions_are_answered(self):
        self.assertIsNone(money_profile.load())

    def test_what_was_saved_comes_back(self):
        saved = money_profile.save(ANSWERS)
        self.assertEqual(saved, {**ANSWERS, "saved_at": "2026-12-28T20:00:00+05:30"})
        self.assertEqual(money_profile.load(), saved)
        self.assertEqual(money_profile.problems(saved), [], "the page sends the saved answers back when it changes one")

    def test_the_answers_stay_in_the_private_folder(self):
        money_profile.save(ANSWERS)
        written = [os.path.join(folder, name) for folder, _, names in os.walk(paths.data()) for name in names]
        self.assertEqual(written, [self.file()])

    def test_skipped_means_unknown_and_never_zero(self):
        money_profile.save({k: v for k, v in ANSWERS.items() if k not in ("monthly", "order_charge")})
        self.assertIsNone(money_profile.load()["monthly"])
        self.assertIsNone(money_profile.load()["order_charge"])

    def test_only_the_questions_are_kept(self):
        self.assertNotIn("password", money_profile.save({**ANSWERS, "password": "x"}))

    def test_wrong_answers_do_not_replace_good_ones(self):
        money_profile.save(ANSWERS)
        with self.assertRaisesRegex(ValueError, "How much do you spend"):
            money_profile.save({**ANSWERS, "spend": None})
        self.assertEqual(money_profile.load()["spend"], 12000)

    def test_a_file_that_cannot_be_used_means_asking_again(self):
        money_profile.save(ANSWERS)
        for damaged in ("{", "[]", "null", '{"spend": 12000}', '{"spend": 0}'):
            with self.subTest(damaged):
                with open(self.file(), "w", encoding="utf-8") as f:
                    f.write(damaged)
                self.assertIsNone(money_profile.load())

    def test_answers_whose_day_has_passed_are_still_there(self):
        money_profile.save({**ANSWERS, "when": "2027-03-01"})
        self.at(NOW + timedelta(days=100))
        self.assertEqual(money_profile.load()["when"], "2027-03-01")

    def test_the_answers_are_looked_at_again_after_a_year(self):
        money_profile.save(ANSWERS)
        self.assertFalse(money_profile.needs_review(money_profile.load()))
        self.at(NOW + timedelta(days=364))
        self.assertFalse(money_profile.needs_review(money_profile.load()))
        self.at(NOW + timedelta(days=366))
        self.assertTrue(money_profile.needs_review(money_profile.load()))

    def test_no_claim_about_the_age_of_answers_without_a_date(self):
        for profile in (None, {}, ANSWERS, {**ANSWERS, "saved_at": "last summer"}):
            self.assertFalse(money_profile.needs_review(profile))


if __name__ == "__main__":
    unittest.main()
