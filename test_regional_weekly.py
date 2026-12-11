import copy
from datetime import datetime,timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import requests
import neonet_trend as bank
import regional_weekly as weekly
from test_neonet_trend import fixture

NOW=datetime(2026,12,10,14,30,tzinfo=bank.KST)
FIXTURES=Path(__file__).parent/'tests'/'fixtures'


def payload(kind='sale'):
    return json.loads((FIXTURES/f'kb-weekly-{kind}.json').read_text(encoding='utf-8'))


def providers():
    sale=weekly.parse_kb(payload());rent=weekly.parse_kb(payload('jeonse'))
    kb=dict(id='kb',sourceUrl=weekly.KB_API,sourceDate=sale[0],previousDate=sale[1],
        checkedAtKst=NOW.isoformat(),data=dict(
            national={'sale':sale[2]['전국'],'jeonse':rent[2]['전국']},
            regions=[dict(region=r,sale=sale[2][r],jeonse=rent[2][r]) for r in bank.REGIONS if r!='신도시']))
    neo=dict(id='neonet',sourceUrl=bank.URL,sourceDate=None,checkedAtKst=NOW.isoformat(),data=bank.parse_page(fixture()))
    return kb,neo


class WeeklyTests(unittest.TestCase):
    def test_official_fixture_scope_identity_and_source_dates(self):
        day,previous,rows=weekly.parse_kb(payload())
        self.assertEqual((day,previous),('2026-11-30','2026-11-23'))
        self.assertEqual(len(rows),17)
        self.assertEqual(rows['서울특별시'],'0.0896060797060288')
        self.assertEqual(rows['전남광주통합특별시'],'-0.0347008305318637')
        self.assertNotIn('신도시',rows)

    def test_numeric_max_never_absolute_value_and_missing_is_not_zero(self):
        for values,expected in [([('kb','-.03'),('neonet','-.10')],'-.03'),
                                ([('kb','-.03'),('neonet',None)],'-.03'),
                                ([('kb','0'),('neonet','-.10')],'0')]:
            self.assertEqual(weekly.number(weekly.choose(values)['value']),weekly.number(expected))
        self.assertIsNone(weekly.choose([('neonet',None)])['value'])
        self.assertEqual(weekly.choose([('kb','0.04'),('neonet','0.04')])['providers'],['kb','neonet'])

    def test_regional_and_sale_rent_choices_are_independent(self):
        kb,neo=providers()
        for row in neo['data']['regions']:
            row.update(sale='0.01',jeonse='0.01')
        first=neo['data']['regions'][0];first['jeonse']='0.90'
        result=weekly.compose([kb,neo],NOW)
        seoul=result['data']['regions'][0]
        self.assertEqual(seoul['saleSelection']['providers'],['kb'])
        self.assertEqual(seoul['jeonseSelection']['providers'],['neonet'])
        newtown=result['data']['regions'][1]
        self.assertEqual(newtown['saleSelection']['comparison'],'single_source')
        self.assertEqual(newtown['saleSelection']['providers'],['neonet'])
        self.assertEqual(result['data']['national']['saleSelection']['providers'],['neonet'])

    def test_zero_rounding_and_unknown_remain_distinct(self):
        self.assertEqual(weekly.display(None),'미확인')
        self.assertEqual(weekly.display('0'),'변동 없음')
        self.assertEqual(weekly.display('-0.00008'),'하락 0.01% 미만')
        self.assertEqual(weekly.display('0.005'),'+0.01%')
        for bad in (True,float('nan'),'Infinity','101','oops',{}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):weekly.number(bad)

    def test_tampering_stale_future_and_wrong_region_are_rejected(self):
        for edit in (lambda p:p.update(sourceDate='2026-12-14',previousDate='2026-12-07'),
                     lambda p:p.update(sourceDate='2026-11-16',previousDate='2026-11-09'),
                     lambda p:p.update(checkedAtKst=(NOW+timedelta(seconds=1)).isoformat()),
                     lambda p:p.update(checkedAtKst=(NOW-timedelta(days=9)).isoformat()),
                     lambda p:p['data']['regions'].pop(),lambda p:p.update(sourceUrl=bank.URL)):
            kb,_=providers();edit(kb)
            with self.assertRaises(ValueError):weekly.compose([kb],NOW)
        kb,neo=providers();snap=weekly.compose([kb,neo],NOW);snap['data']['regions'][0]['sale']='99'
        with self.assertRaises(ValueError):weekly.format_digest(snap,NOW)

    def test_parser_rejects_period_region_and_number_mutations(self):
        for edit in (lambda p:p['dataBody']['data'].update(업데이트일자='20261207'),
                     lambda p:p['dataBody']['data']['날짜리스트'].__setitem__(-1,'20261201'),
                     lambda p:p['dataBody']['data']['데이터리스트'][0].update(지역명='서울'),
                     lambda p:p['dataBody']['data']['데이터리스트'][0]['dataList'].pop(),
                     lambda p:p['dataBody']['data']['데이터리스트'][0]['dataList'].__setitem__(-1,None)):
            p=payload();edit(p)
            with self.assertRaises(ValueError):weekly.parse_kb(p)

    def test_concise_output_preserves_values_and_internal_source_evidence(self):
        kb,neo=providers();snapshot=weekly.compose([kb,neo],NOW)
        evidence=copy.deepcopy(snapshot)
        body=weekly.format_digest(snapshot,NOW)
        for expected in ('📈 부동산 주간 시세동향\n\n🏠 전국 변동률\n',
                         '선택값 기준','전국 3.3㎡당 시세\n'):
            self.assertIn(expected,body)
        for removed in ('[',']','KB','뱅크','기준일','조회','단독','동일 기준주차','해석하지'):
            self.assertNotIn(removed,body)
        self.assertTrue(body.splitlines()[-1].startswith('강원  '))
        self.assertIn('제주  ',body.splitlines()[-1])
        self.assertEqual(snapshot,evidence)
        for key in ('sale','jeonse'):
            for row in snapshot['data']['regions']:
                self.assertIn(row[key+'Selection']['comparison'],('compared','single_source','unavailable'))

    def test_partial_and_total_failure_keep_original_provider_clocks(self):
        kb,neo=providers();original=weekly.compose([kb,neo],NOW)
        with tempfile.TemporaryDirectory() as directory:
            old_cwd=os.getcwd();os.chdir(directory)
            try:
                path=Path(bank.CACHE);path.write_text(json.dumps(original),encoding='utf-8')
                later=NOW+timedelta(hours=1)
                with patch.object(weekly,'fetch_kb',side_effect=requests.ConnectTimeout()),patch.object(bank,'fetch_snapshot',return_value=neo['data']):
                    body=bank.collect(now=later,path=path)
                saved=json.loads(path.read_text())
                self.assertEqual(saved['providers'][0]['checkedAtKst'],NOW.isoformat())
                self.assertEqual(saved['failedProviders'],['kb'])
                self.assertNotIn('갱신 실패:',body)
                with patch.object(weekly,'fetch_kb',side_effect=requests.ConnectTimeout()),patch.object(bank,'fetch_snapshot',side_effect=requests.ConnectTimeout()):
                    bank.collect(now=later+timedelta(hours=1),path=path)
                retained=json.loads(path.read_text())
                self.assertEqual(retained['checkedAtKst'],saved['checkedAtKst'])
                self.assertEqual(retained['providers'],saved['providers'])
            finally:os.chdir(old_cwd)

    def test_unavailable_provider_is_not_claimed_as_compared(self):
        _,neo=providers()
        result=weekly.compose([neo],NOW,failed=['kb'])
        body=weekly.format_digest(result,NOW)
        self.assertNotIn('KB:',body)
        self.assertEqual(result['failedProviders'],['kb'])
        self.assertTrue(all(r['saleSelection']['comparison']=='single_source' for r in result['data']['regions']))


if __name__=='__main__':unittest.main()
