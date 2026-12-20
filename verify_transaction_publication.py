"""Transactions must match today's completed source even before noon."""
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from gen_briefing import KST
from morning_source_publication import verify_source_card
from transaction_schedule import off_day_notice, production_day, verify_body


def main():
    today = datetime.now(KST).date()
    local = (Path(f'transactions-{today.isoformat()}.txt').read_text(encoding='utf-8').strip()
             if production_day(today) else off_day_notice(today))
    if not verify_body(local, today):
        raise SystemExit('Today transaction source is missing or incomplete')
    for attempt in range(12):
        try:
            response = requests.get('https://busanfransisco-source.github.io/naver-realestate-bot/briefing.html', params={'transactions_verify': time.time_ns()}, timeout=20)
            response.raise_for_status()
            soup = BeautifulSoup(response.content.decode('utf-8'), 'html.parser')
            verify_source_card(soup, 'transactions', 19, local)
            disabled = soup.select_one('#ta-transactions').find_parent('section').select_one('button.copy-btn').has_attr('disabled')
            if disabled == production_day(today):
                raise ValueError('Unexpected copy button state')
            print('PASS: public box 19 exactly matches today source or non-production notice')
            return
        except (requests.RequestException, ValueError):
            pass
        if attempt < 11:
            time.sleep(10)
    raise SystemExit('Public box 19 does not match today collected source')

if __name__ == '__main__':
    main()
