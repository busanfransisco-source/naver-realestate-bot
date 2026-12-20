from unittest import TestCase
from unittest.mock import patch, Mock
from collections import Counter
from datetime import date
from tempfile import TemporaryDirectory
from pathlib import Path
from http.client import RemoteDisconnected
import json
import realestate_transactions_fetch as api
from morning_briefing_contract import _body_issues
from ensure_transactions_daily import recover


class GapTests(TestCase):
    def test_new_heading_needs_both_rates(self):
        text = "📈 부동산 주간 시세동향\n전국 3.3㎡당 시세 매매 1,910만원 · 전세 1,072만원\n🏠 전국 변동률\n\n매매가 +0.26%\n전세가 +0.28%\n지역별 매매가 변동률\n지역별 전세가 변동률"
        check = lambda s: _body_issues("trend",s,date.today(),{})
        self.assertFalse(check(text))
        self.assertTrue(check(text.replace("전세가 +0.28%", "")))

    @patch.object(api.time, "sleep")
    def test_only_gap_retried(self, sleep):
        calls = Counter()
        def fetch(key,url,code,*args):
            calls[code] += 1
            if code == "B" and calls[code] <= 1:
                raise RemoteDisconnected()
            return [code]
        regions = Mock()
        regions.read_text.return_value = '{"A":"a","B":"b","C":"c"}'
        with patch.object(api,"REGION_CODES_PATH",regions), patch.object(api,"api_months",return_value=["202612"]), patch.object(api,"fetch_api_region_month",fetch):
            self.assertCountEqual(api.fetch_nationwide_api(date.today(),"test"),"ABC")
            self.assertEqual(calls,dict(A=1,B=2,C=1))
            calls["B"] = -10
            with self.assertRaises(RuntimeError):
                api.fetch_nationwide_api(date.today(),"test")

    @patch.object(api.time, "sleep")
    def test_more_than_sixteen_disconnects_preserve_successes(self, sleep):
        calls = Counter()
        codes = {str(i):str(i) for i in range(50)}
        def fetch(key, url, code, *args):
            calls[code] += 1
            if 0 <= int(code) <= 20 and calls[code] <= 2:
                raise RuntimeError("request failed") from RemoteDisconnected()
            return [code]
        regions = Mock()
        regions.read_text.return_value = json.dumps(codes)
        with patch.object(api,"REGION_CODES_PATH",regions), patch.object(api,"api_months",return_value=["202612"]), patch.object(api,"fetch_api_region_month",fetch):
            self.assertCountEqual(api.fetch_nationwide_api(date.today(),"test"),codes.keys())
        self.assertEqual(calls, {c:3 if 0 <= int(c) <= 20 else 1 for c in codes})

    def test_verified_direct_count_only(self):
        day = date(2026,12,18)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            text = "12/18(금) 신규 등록 실거래가\n\n전국 2건 (🔥0)\n분양권/입주권 집계 미확인(비교 기준 미확보)\n[지역별 실거래가]\n서울 2건 (🔥0)"
            source = root/"transactions-2026-12-18.txt"
            source.write_text(text,encoding="utf8")
            state = dict(last_output_date=str(day),presale_status="baseline_pending",today_new_records=[{},{}])
            (root/"transactions-state.json").write_text(json.dumps(state),encoding="utf8")
            summary=dict(totalCount=2,allTimeHighCount=0,oneHundredMillionClubCount=0,
                         oneHundredMillionClubAllTimeHighCount=0,preconstructedSaleCount=1,
                         sidoStats=[dict(count=2,allTimeHighCount=0)])
            with patch("apt_today_closings_fetch.parse_today_summary",return_value=summary), patch("ensure_transactions_daily.summary_date",side_effect=[date(2026,12,17),day]):
                recover(day,root,Mock())
                self.assertEqual(source.read_text(encoding="utf8"),text)
                recover(day,root,Mock())
                self.assertEqual(source.read_text(encoding="utf8"),text.replace("집계 미확인(비교 기준 미확보)", "1건"))
