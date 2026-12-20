import unittest
from datetime import datetime
from unittest.mock import patch
from pathlib import Path
from briefing_health import inspect, KEYS, KST
from validate_policy import validate
from gen_briefing import SLOT_BY_KEY


class HealthTests(unittest.TestCase):
    def page(self):
        return ''.join(f'<section class="card" data-slot="{SLOT_BY_KEY[k]}"><textarea id="ta-{k}">2026-10-06\n' +
                       '자료 설명입니다. ' * 40 + '</textarea></section>' for k in KEYS)

    def test_all_28_active_cards_checked_and_partial_gold_rejected(self):
        rows = inspect(self.page(), datetime(2026, 10, 6, 15, tzinfo=KST))
        self.assertEqual(len(rows), 28)
        self.assertFalse({'seoulcommerce','cryptofear','wikiinterest'} & {row['key'] for row in rows})
        row = next(r for r in rows if r['key'] == 'metalcoin')
        self.assertEqual(row['status'], 'failed')
        self.assertIn('missing required item: 국제 금', row['issues'])

    def test_stale_analysis7_cannot_pass(self):
        page = self.page().replace('id="ta-analysis7">2026-10-06', 'id="ta-analysis7">2026-09-30')
        row = next(row for row in inspect(page, datetime(2026, 10, 6, 15, tzinfo=KST)) if row['key'] == 'analysis7')
        self.assertEqual(row['status'], 'failed')
        self.assertIn('not today material', row['issues'])

    def test_pending_before_collection_deadline(self):
        page = self.page().replace('id="ta-transactions">2026-10-06', 'id="ta-transactions">수집 중입니다')
        self.assertEqual(inspect(page, datetime(2026, 10, 6, 6, tzinfo=KST))[KEYS.index('transactions')]['status'], 'pending')

    def test_weekly_books_use_source_period_but_reject_future_collection_date(self):
        from test_morning_cloud_prepare import NOW, fixture_sources
        body=fixture_sources()[0][7]
        original=self.page()
        start=original.index('id="ta-books">')+len('id="ta-books">')
        end=original.index('</textarea>',start)
        for day,expected in (('20','ok'),('22','failed')):
            page=original[:start]+body.replace('10월 21일',f'10월 {day}일')+original[end:]
            row=inspect(page,NOW.replace(hour=15))[KEYS.index('books')]
            self.assertEqual(row['status'],expected,row['issues'])
            if expected=='failed':
                self.assertIn('YES24 report date is future',row['issues'])

    def test_explicit_optional_book_notice_is_not_a_global_health_failure(self):
        from yes24_books import UNAVAILABLE_DIGEST
        page=self.page()
        start=page.index('id="ta-books">')+len('id="ta-books">')
        end=page.index('</textarea>',start)
        page=page[:start]+UNAVAILABLE_DIGEST+page[end:]
        row=inspect(page,datetime(2026,10,25,9,tzinfo=KST))[KEYS.index('books')]
        self.assertEqual(row['status'],'omitted')

    def test_missing_card_detected(self):
        rows = inspect(self.page().replace('ta-ai', 'ta-wrong'), datetime(2026, 10, 6, 15, tzinfo=KST))
        self.assertIn('missing/duplicate/wrong slot', rows[KEYS.index('ai')]['issues'])

    def test_transaction_missing_is_failure_after_seven_not_noon(self):
        page = self.page().replace('id="ta-transactions">2026-10-06', 'id="ta-transactions">수집 중입니다')
        row = inspect(page, datetime(2026, 10, 6, 7, 30, tzinfo=KST))[KEYS.index('transactions')]
        self.assertEqual(row['status'], 'failed')

    def test_workflows_gate_after_publish(self):
        for name in ('manual-briefing', 'naver-realestate', 'daily-data-cards', 'weather'):
            text = Path(f'.github/workflows/{name}.yml').read_text(encoding='utf-8')
            self.assertIn('briefing_health.py --url', text)

        transactions = Path('.github/workflows/transactions.yml').read_text(encoding='utf-8')
        self.assertGreater(transactions.index('python verify_transaction_publication.py'), transactions.rindex('git push'))
        self.assertIn('path: briefing-health.json', transactions)
        self.assertIn('report_public_health(response.content.decode', Path(
            'verify_transaction_publication.py').read_text(encoding='utf-8'))

        fortune = Path('.github/workflows/fortune.yml').read_text(encoding='utf-8')
        self.assertGreater(fortune.index('python verify_fortune_publication.py'), fortune.index('git push'))
        self.assertNotIn('briefing_health.py --url', fortune)
        before_jobs, jobs = fortune.split('\njobs:\n', 1)
        publish, verify = jobs.split('\n  verify:\n', 1)
        self.assertNotIn('concurrency:', before_jobs)
        self.assertIn('group: manual-briefing', publish)
        self.assertIn('needs: fetch', verify)
        self.assertIn('ref: ${{ needs.fetch.outputs.published_sha }}', verify)
        self.assertNotIn('concurrency:', verify)

    def test_retired_cards_are_not_health_or_recovery_targets(self):
        from briefing_health import REPAIR
        retired={'seoulcommerce','cryptofear','wikiinterest'}
        page=self.page()+''.join('<section class="card" data-slot="20"><textarea id="ta-'+k+'">미수집</textarea></section>' for k in retired)
        rows=inspect(page,datetime(2026,10,6,9,tzinfo=KST))
        self.assertFalse(retired & {row['key'] for row in rows})
        self.assertFalse(retired & set(REPAIR))


if __name__ == '__main__':
    unittest.main()
