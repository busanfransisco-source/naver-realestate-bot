import unittest
from datetime import date
from pathlib import Path

from ensure_transactions_daily import complete_today
from verify_transaction_publication import verify_body


class IntegrityTests(unittest.TestCase):
    def test_reject_broken_totals_and_missing_highs_in_both_source_formats(self):
        for day in (date(2026, 12, 17), date(2026, 12, 19)):
            body = Path(__file__).with_name(f"transactions-{day}.txt").read_text(encoding="utf8")
            for check in (complete_today, verify_body):
                self.assertTrue(check(body, day))
                for bad in (body[:55], body.split("[주요 신고가]")[0],
                            body.replace("전국 ", "전국 9", 1),
                            body.replace("서울 ", "서울 9", 1),
                            body.replace("신고가 ", "", 2)):
                    with self.subTest(day=day, check=check.__name__, size=len(bad)):
                        self.assertFalse(check(bad, day))
