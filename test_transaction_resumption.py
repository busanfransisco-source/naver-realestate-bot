from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from xml.etree import ElementTree as ET

import yaml

import ensure_transactions_daily as daily
import realestate_transactions_fetch as api
from verify_transaction_publication import report_public_health


def page(no, total, n):
    return (f'<response><resultCode>000</resultCode><pageNo>{no}</pageNo>'
            f'<totalCount>{total}</totalCount>' + '<item><cdealDay>1</cdealDay></item>' * n
            + '</response>').encode()


class TransactionRecovery(TestCase):
    @patch.object(api.time, "sleep")
    def test_partial_second_page_retries_that_page_only(self, sleep):
        with patch.object(api.urllib.request, 'urlopen', side_effect=[
            BytesIO(page(1, 1001, 1000)), BytesIO(page(2, 1001, 0)), BytesIO(page(2, 1001, 1))
        ]) as get:
            self.assertEqual(api.fetch_api_region_month('test', api.APT_API_URL, '11110', 'region', '202612'), [])
            self.assertEqual([call.args[0].full_url.split('pageNo=')[1][0] for call in get.call_args_list],
                             ['1', '2', '2'])

    def test_zero_requires_verified_response(self):
        self.assertEqual(api.parse_api_page(page(1, 0, 0), 1), (0, []))
        for bad in (page(2, 0, 0), page(1, 1, 0), page(1, 0, 1), b'<r><totalCount>0</totalCount></r>'):
            with self.assertRaises(ET.ParseError):
                api.parse_api_page(bad, 1)

    def test_changing_totals_cannot_mix_pages(self):
        with patch.object(api, 'api_request', side_effect=[(1001, []), (1002, [])]):
            with self.assertRaises(ET.ParseError):
                api.fetch_api_region_month('test', api.APT_API_URL, '11110', 'region', '202612')

    def test_forbidden_does_not_retry(self):
        with patch.object(api.urllib.request, 'urlopen', side_effect=HTTPError('', 403, '', {}, None)) as get:
            with self.assertRaises(RuntimeError):
                api.api_request(api.APT_API_URL, 'test', '11110', '202612', 1)
            get.assert_called_once()

    def test_restore_requires_matching_snapshot(self):
        import json
        today = date(2026, 12, 19)
        record = dict(is_presale=False, is_record=True, region_name='서울특별시 종로구', dong='동',
                      building_name='단지', area=84, deal_amount=100000, floor='5', price_per_pyeong=3000,
                      year='2026', month='12', day='19', property_type='아파트')
        body = api.build_digest(today, [record])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'transactions-state.json').write_text(json.dumps(dict(
                version=api.STATE_VERSION, last_output_date=str(today), collected_at='2026-12-19T06:10:00+09:00',
                today_presale_count=0, presale_status='ok', today_new_records=[record])), encoding='utf8')
            dated = root/'transactions-2026-12-19.txt'
            dated.write_text(body[:30], encoding='utf8')
            self.assertFalse(daily.restore_snapshot(today, root))
            (root/'transactions.txt').write_text(body, encoding='utf8')
            self.assertFalse(daily.restore_snapshot(date(2026,12,18), root))
            fetch = Mock()
            self.assertTrue(daily.recover(today, root, fetch=fetch, sleeper=Mock()))
            fetch.assert_not_called()
            self.assertEqual(dated.read_text(encoding='utf8').strip(), body.strip())

    def test_verification_outside_publish_lock(self):
        jobs = yaml.safe_load(Path('.github/workflows/transactions.yml').read_text(encoding='utf8'))['jobs']
        self.assertNotIn('concurrency', jobs['verify'])
        self.assertEqual(jobs['verify']['needs'], 'publish')
        self.assertIn('needs.publish.outputs.revision', str(jobs['verify']))
        self.assertIn('git diff --exit-code --quiet', str(jobs['publish']))

    def test_other_card_failure_warns_but_bad_slot_blocks(self):
        row = dict(key='shortnews', slot=3, status='failed', issues=['stale'], sha256='abc')
        with TemporaryDirectory() as folder, patch('briefing_health.inspect', return_value=[row]), patch('builtins.print') as log:
            report = Path(folder)/'health.json'
            report_public_health('', datetime.now(api.KST), report)
            self.assertIn('::warning::', log.call_args.args[0])
            row['issues'] = ['missing/duplicate/wrong slot']
            with self.assertRaises(ValueError):
                report_public_health('', datetime.now(api.KST), report)
