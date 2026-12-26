"""Transactions must match today's completed source even before noon."""
import json
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from gen_briefing import KST
from morning_source_publication import verify_source_card
from transaction_schedule import off_day_notice, production_day, verify_body, low_volume


def report_public_health(html, now, report=Path("briefing-health.json")):
    from briefing_health import inspect
    rows = inspect(html, now)
    structural = any(issue.startswith(("missing/duplicate/wrong slot", "page must contain"))
                     for row in rows for issue in row["issues"])
    local = inspect(Path("briefing.html").read_text(encoding="utf8"), now)
    matches = not structural and [(r["key"], r["sha256"]) for r in local] == [
        (r["key"], r["sha256"]) for r in rows]
    if not matches and not structural:
        print("::warning::Other public cards differ from the transaction publish revision")
    report.write_text(json.dumps(dict(checkedAtKst=now.isoformat(), cards=rows,
                                      scope="transactions", publicMatches=matches),
                                 ensure_ascii=False, indent=2), encoding="utf8")
    if structural or any(r["key"] == "transactions" and r["status"] == "failed" for r in rows):
        raise ValueError("Invalid card structure or transaction health")
    for row in rows:
        if row["status"] == "failed":
            print(f"::warning::Separate card health failure: {row['slot']} {row['key']}")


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
            suppressed = low_volume(local, today)
            verify_source_card(soup, 'transactions', 19, '' if suppressed else local)
            card = soup.select_one('#ta-transactions').find_parent('section')
            if card.get('data-low-highs-date') != (today.isoformat() if suppressed else None):
                raise ValueError('Unexpected transaction suppression')
            disabled = soup.select_one('#ta-transactions').find_parent('section').select_one('button.copy-btn').has_attr('disabled')
            if disabled != (suppressed or not production_day(today)):
                raise ValueError('Unexpected copy button state')
            report_public_health(response.content.decode('utf8'), datetime.now(KST))
            print('PASS: public box 19 matches verified publication rule')
            return
        except (requests.RequestException, ValueError):
            pass
        if attempt < 11:
            time.sleep(10)
    raise SystemExit('Public box 19 does not match today collected source')

if __name__ == '__main__':
    main()
