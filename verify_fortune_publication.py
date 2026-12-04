"""Verify only today's published box 1 against the validated local source."""
from datetime import datetime
import time

from bs4 import BeautifulSoup
import requests

from fortune_fetch import KST, saved_report, valid_report
from morning_source_publication import BASE, verify_source_card


def verify_fortune_page(html, expected, day):
    if not valid_report(expected, day):
        raise ValueError("local source lacks today's twelve complete zodiac sections")
    soup = BeautifulSoup(html, 'html.parser')
    verify_source_card(soup, 'fortune', 1, expected)
    heading = soup.select_one('section[data-slot="1"] h2')
    if not heading or not heading.get_text(' ', strip=True).startswith('1.'):
        raise ValueError('website fortune heading mismatch')
    if "const text = window['__content_' + key] || previewValue;" not in html:
        raise ValueError('website fortune copy implementation mismatch')


def main():
    now = datetime.now(KST)
    expected = saved_report(now)
    if not expected:
        raise SystemExit("Box 1 source validation failed: no complete same-day fortune")
    for attempt in range(2):
        try:
            response = requests.get(BASE + 'briefing.html',
                                    params={'fortuneVerify': time.time_ns()}, timeout=15,
                                    headers={'Cache-Control': 'no-cache'})
            response.raise_for_status()
            response.encoding = 'utf-8'
            if datetime.now(KST).date() != now.date():
                raise SystemExit('Box 1 verification crossed the KST date boundary')
            verify_fortune_page(response.text, expected, now.date())
        except (requests.RequestException, ValueError) as exc:
            print(f'Box 1 public check {attempt + 1}/2: {exc}', flush=True)
        else:
            print('Box 1 MATCH: same-day source, public slot, preview and copy body')
            return
        if attempt == 0:
            time.sleep(50)
    raise SystemExit('Box 1 public verification failed; check the Pages deployment before retrying')


if __name__ == '__main__':
    main()
