"""Check public deployment and source usability separately; no credentials or sending."""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from production_data_cards import CACHE, KEYS, KST, load_contents, valid_card, daily_seoul_snapshot, stored_wiki_snapshot
from gen_briefing import LIVE_KEYS

BASE = 'https://busanfransisco-source.github.io/naver-realestate-bot/'


def assess(cache, page, public_cache, now, *, active_keys=None):
    soup = BeautifulSoup(page, 'html.parser')
    cards = cache.get('cards', {})
    selected = [key for key in KEYS if key in LIVE_KEYS] if active_keys is None else list(active_keys)
    expected = load_contents(CACHE, now=now) if selected else {}
    result = {'checkedAtKst': now.isoformat(), 'expectedGeneratedAtKst': cache.get('generatedAtKst'),
              'publicGeneratedAtKst': public_cache.get('generatedAtKst'), 'cards': {}}
    matched = len(soup.select('section.card')) == len(LIVE_KEYS)
    if active_keys is None:
        matched = matched and not any(soup.select_one('#ta-'+key) for key in KEYS if key not in LIVE_KEYS)
    if selected:
        matched = matched and cache == public_cache
    for key in selected:
        entry = cards.get(key, {})
        area = soup.select_one('#ta-' + key)
        body_matches = bool(area and area.get_text() == expected[key])
        usable = valid_card(key, entry, now)
        expiry = entry.get('expiresAtKst')
        remaining = max(0, int((datetime.fromisoformat(expiry) - now).total_seconds())) if usable else 0
        parent = area.find_parent('section') if area else None
        expiry_guard = bool(not usable and area and area.get_text() == entry.get('body')
                            and parent and expiry and parent.get('data-expires') == expiry
                            and datetime.fromisoformat(expiry) <= now
                            and 'refreshDataCardExpiry' in page)
        result['cards'][key] = {'publicBodyMatches': body_matches, 'browserExpiryGuardPresent': expiry_guard,
                                'dailySnapshotReady': key == 'seoulcommerce' and entry.get('ready') is True and daily_seoul_snapshot(entry, now),
                                'sourceUsableNow': usable,
                                'retainedForDisplay': key == 'wikiinterest' and not usable and stored_wiki_snapshot(entry, now),
                                'remainingSourceSeconds': remaining, 'sourceWindow': entry.get('sourceWindow'),
                                'refreshStatus': entry.get('refreshStatus'), 'failureReason': entry.get('failureReason')}
        matched = matched and (body_matches or expiry_guard)
    result['deploymentMatched'] = matched
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--attempts', type=int, default=12)
    args = parser.parse_args()
    active = any(key in LIVE_KEYS for key in KEYS)
    local = json.loads(CACHE.read_text(encoding='utf-8')) if active else {}
    result = {}
    for attempt in range(args.attempts):
        now = datetime.now(KST)
        try:
            query = {'verify': local.get('generatedAtKst',now.isoformat()), 'attempt': attempt}
            page = requests.get(BASE + 'briefing.html', params=query, timeout=15)
            page.raise_for_status()
            remote_cache = {}
            if active:
                remote = requests.get(BASE + 'data-cards.json', params=query, timeout=15)
                remote.raise_for_status()
                remote_cache = remote.json()
            result = assess(local, page.text, remote_cache, now)
        except (requests.RequestException, ValueError):
            result = {'checkedAtKst': now.isoformat(), 'deploymentMatched': False,
                      'failureReason': '공개 배포 조회 또는 형식 검증 실패'}
        if result.get('deploymentMatched'):
            break
        if attempt + 1 < args.attempts:
            time.sleep(8)
    target = Path('tmp/data-card-deployment-audit.json')
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get('deploymentMatched'):
        raise SystemExit('Public deployment does not match the collected snapshot')


if __name__ == '__main__':
    main()
