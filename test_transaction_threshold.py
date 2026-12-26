import unittest
from datetime import datetime
from unittest.mock import patch
from bs4 import BeautifulSoup

import gen_briefing as gen
from transaction_schedule import low_volume, report_title
from morning_source_publication import verify_source_card


def source(n, today):
    return (f"{report_title(today)}\n전국 250건 (🔥{n})\n분양권/입주권 88건\n"
            f"[지역별 실거래가]\n서울 250건 (🔥{n})\n" +
            "\n".join(f"단지{i} 5억 신고가 2천/전용평" for i in range(n))).strip()


class PublicationThreshold(unittest.TestCase):
    def test_national_highs_only(self):
        now = datetime(2026, 12, 26, 10, tzinfo=gen.KST)
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 26, 10, tzinfo=tz)

        for n in (0, 1, 30, 31):
            body = source(n, now.date())
            with self.subTest(n=n), patch.object(gen, 'datetime', Clock), \
                    patch.object(gen, 'read_transactions_text', return_value=body):
                soup = BeautifulSoup(gen.build_html(), 'html.parser')
                card = soup.select_one('section[data-slot="19"]')
                verify_source_card(soup, 'transactions', 19, '' if n <= 30 else body)
                self.assertEqual(card.select_one('button').has_attr('disabled'), n <= 30)
                self.assertEqual(card.has_attr('data-low-highs-date'), n <= 30)

    def test_incomplete_is_not_a_skip(self):
        day = datetime(2026, 12, 26).date()
        for body in ('', '집계 대기', source(30, day).replace('서울 250', '서울 249'),
                     source(0, day).replace('12/26', '12/25')):
            self.assertFalse(low_volume(body, day))
