import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import civic_bite as civic
import gen_briefing

NOW = datetime(2026,12,11,22,tzinfo=civic.KST)


def item():
    return json.loads(Path('civic-bites/2026-12-11.json').read_text(encoding='utf-8'))


class CivicBiteTests(unittest.TestCase):
    def test_box_identity_and_existing_slots_survive_new_body(self):
        with patch('civic_bite.load_report', return_value=civic.render(item())):
            page=gen_briefing.build_html()
        civic.check_page(page,civic.render(item()))
        soup=BeautifulSoup(page,'html.parser')
        self.assertEqual(len(soup.select('section.card')),28)
        self.assertEqual([int(s['data-slot']) for s in soup.select('section.card')],
                         list(range(1,21))+list(range(23,31)))
        self.assertNotIn('ta-seoulcommerce',page)
        self.assertNotIn('ta-cryptofear',page)
        self.assertNotIn('ta-wikiinterest',page)

    def test_mismatched_copy_or_slot_cannot_pass(self):
        with patch('civic_bite.load_report',return_value=civic.render(item())):
            page=gen_briefing.build_html()
        for changed in (page.replace("copySection('civicbite', this)","copySection('seoulcommerce', this)"),
                        page.replace('data-slot="20"','data-slot="21"'),
                        page.replace('window.__content_civicbite =','window.__content_wrong =')):
            with self.assertRaises(ValueError):civic.check_page(changed,civic.render(item()))

    def test_missing_and_previous_day_never_become_todays_editorial(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory); (p/'2026-12-11.json').write_text(json.dumps(item()),encoding='utf-8')
            self.assertNotEqual(civic.load_report(NOW,p),civic.EMPTY)
            self.assertEqual(civic.load_report(NOW+timedelta(days=1),p),civic.EMPTY)
            with self.assertRaises(ValueError):civic.validate(item(),NOW+timedelta(days=1),p)

    def test_corrupt_daily_data_cannot_break_other_cards(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'2026-12-11.json'
            for value in ([],None,{'schemaVersion':1,'date':'2026-12-11','checkedAtKst':NOW.isoformat()},
                          {**item(),'term':[]},{**item(),'sources':['bad','bad']}):
                p.write_text(json.dumps(value),encoding='utf-8')
                self.assertEqual(civic.load_report(NOW,directory),civic.EMPTY)

    def test_sources_dates_and_complete_structure_are_required(self):
        for change in (lambda i:i.update(date='2026-12-12'),
                       lambda i:i.update(checkedAtKst='2026-12-12T01:00:00+09:00'),
                       lambda i:i['issues'].pop(),lambda i:i['sources'].pop(),
                       lambda i:i['sources'][0].update(publishedDate='2026-12-12'),
                       lambda i:i['sources'][0].update(url='https://example.com/?utm_source=ad')):
            value=item();change(value)
            with tempfile.TemporaryDirectory() as directory,self.assertRaises(ValueError):
                civic.validate(value,NOW,directory)

    def test_recent_topic_and_news_reuse_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            old=copy.deepcopy(item());old['date']='2026-12-10'
            path=Path(directory)/'2026-12-10.json';path.write_text(json.dumps(old),encoding='utf-8')
            with self.assertRaises(ValueError):civic.validate(item(),NOW,directory)
            old['topicKey']='a-different-topic';path.write_text(json.dumps(old),encoding='utf-8')
            with self.assertRaises(ValueError):civic.validate(item(),NOW,directory)


if __name__ == '__main__':unittest.main()
