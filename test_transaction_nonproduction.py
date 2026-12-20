import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import ensure_transactions_daily as recovery
import gen_briefing
from briefing_health import inspect, KEYS
from transaction_schedule import production_day, off_day_notice
from verify_transaction_publication import verify_body


class NonProductionTests(unittest.TestCase):
    def test_only_kst_tuesday_through_saturday_are_production_days(self):
        for day in range(7, 14):
            today = date(2026, 12, day)
            self.assertEqual(production_day(today), day in range(8, 13))

    def test_sunday_and_monday_do_not_fetch_repair_or_mutate_sources(self):
        for day in (13, 14):
            today = date(2026, 12, day)
            with self.subTest(day=day), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'transactions.txt'
                path.write_text('previous verified source', encoding='utf-8')
                fetch = Mock(side_effect=AssertionError('must not query on off days'))
                with patch('transaction_presale.repair_outputs') as repair:
                    self.assertTrue(recovery.recover(today, folder, fetch=fetch))
                self.assertTrue(recovery.check_today(folder, today))
                fetch.assert_not_called()
                repair.assert_not_called()
                self.assertEqual(list(Path(folder).iterdir()), [path])
                self.assertEqual(path.read_text(encoding='utf-8'), 'previous verified source')

    def test_off_day_render_ignores_even_a_same_day_existing_count_file(self):
        for day in (13, 14):
            today = date(2026, 12, day)
            with patch.object(gen_briefing.Path, 'exists', side_effect=AssertionError('must not read old counts')):
                body = gen_briefing.read_transactions_text(today)
            self.assertEqual(body, off_day_notice(today))
            self.assertTrue(verify_body(body, today))
            self.assertNotIn('전국 0건', body)
            self.assertFalse(verify_body(f'{today.month}/{today.day} 신규 등록 실거래가\n전국 10건', today))

    def test_health_skips_intentional_off_day_but_rejects_old_numbers(self):
        for day in (13, 14):
            now = datetime(2026, 12, day, 15, tzinfo=recovery.KST)
            def page(body):
                return ''.join(f'<section class="card" data-slot="{gen_briefing.SLOT_BY_KEY[k]}">'
                               f'<textarea id="ta-{k}">{body if k == "transactions" else "fixture"}</textarea></section>'
                               for k in KEYS)
            good = next(r for r in inspect(page(off_day_notice(now.date())), now) if r['key'] == 'transactions')
            self.assertEqual((good['status'], good['issues']), ('skipped', []))
            wrong = next(r for r in inspect(page('12/12(토) 신규 등록 실거래가\n전국 500건'), now) if r['key'] == 'transactions')
            self.assertEqual(wrong['status'], 'failed')

    def test_direct_collectors_skip_all_modes_without_network_or_state_writes(self):
        import realestate_transactions_fetch as official
        import apt_today_closings_fetch as alternative
        for day in (13, 14):
            clock = datetime(2026, 12, day, 12, tzinfo=recovery.KST)
            with patch.object(official, 'datetime') as time, patch.object(official, 'collect_transaction_rows') as fetch, \
                    patch('transaction_presale.refresh') as refresh, patch('transaction_presale.fetch_payload') as payload:
                time.now.return_value = clock
                for args in ([], ['--refresh-presale-only'], ['--presale-payload', clock.date().isoformat()]):
                    official.main(args)
                fetch.assert_not_called(); refresh.assert_not_called(); payload.assert_not_called()
            with patch.object(alternative, 'datetime') as time, patch.object(alternative, 'fetch_page_html') as fetch:
                time.now.return_value = clock
                alternative.main()
                fetch.assert_not_called()

    def test_tuesday_still_requires_real_source_and_retains_existing_render(self):
        today = date(2026, 12, 15)
        self.assertFalse(recovery.check_today('/not-existing', today))
        self.assertFalse(verify_body(off_day_notice(date(2026, 12, 14)), today))
        with patch.object(gen_briefing.Path, 'exists', return_value=True), \
                patch.object(gen_briefing.Path, 'read_text', return_value='12/15(화) 신규 등록 실거래가\n전국 100건 (🔥0)\n분양권/입주권 0건\n[지역별 실거래가]\n서울 100건 (🔥0)'):
            self.assertIn('전국 100건', gen_briefing.read_transactions_text(today))


if __name__ == '__main__':
    unittest.main()
