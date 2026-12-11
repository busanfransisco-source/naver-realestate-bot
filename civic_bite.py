"""Box 20: a researched, dated editorial; never synthesize missing daily text."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

KST = timezone(timedelta(hours=9))
DIRECTORY = Path('civic-bites')
TITLE = '📬 오늘의 시사 한입'
EMPTY = TITLE + '\n\n집계 대기 · 오늘의 원문 검증과 새 원고 준비 후 업데이트됩니다.'


def validate(item, now=None, directory=None):
    now = now or datetime.now(KST)
    if not isinstance(item, dict) or item.get('schemaVersion') != 1 or item.get('date') != now.date().isoformat():
        raise ValueError('civic bite must be an editorial for today')
    checked = datetime.fromisoformat(item['checkedAtKst'])
    if checked.utcoffset() != timedelta(hours=9) or not timedelta(0) <= now-checked <= timedelta(days=1):
        raise ValueError('civic bite source check clock is invalid')
    for key in ('topicKey', 'title', 'selectionReason', 'news', 'takeaway', 'example'):
        if not isinstance(item.get(key), str) or len(item[key].strip()) < 5:
            raise ValueError('civic bite missing ' + key)
    points = item.get('issues')
    if not isinstance(points, list) or len(points) != 3:
        raise ValueError('civic bite requires three issues')
    term = item.get('term', {})
    if not isinstance(term, dict) or not all(isinstance(term.get(k), str) and term[k].strip() for k in ('name','explanation')):
        raise ValueError('civic bite requires a term and explanation')
    if any(not isinstance(p, dict) or not all(isinstance(p.get(k), str) and p[k].strip()
                                            for k in ('title','body')) for p in points):
        raise ValueError('civic bite issue is incomplete')
    sources = item.get('sources', [])
    if (not isinstance(sources, list) or len(sources) < 2
            or not all(isinstance(s, dict) for s in sources)
            or not {'news','primary'} <= {s.get('kind') for s in sources}):
        raise ValueError('civic bite needs a news original and primary evidence')
    urls = set()
    for source in sources:
        url = source['url']; parts = urlsplit(url)
        if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
                or any(k.startswith('utm_') or k == 'fbclid' for k in parse_qs(parts.query))
                or url in urls or not source.get('title')):
            raise ValueError('civic bite source URL is invalid or duplicated')
        urls.add(url)
        published = date.fromisoformat(source['publishedDate'])
        if published > now.date() or source['kind'] == 'news' and (now.date()-published).days > 7:
            raise ValueError('civic bite news date is future or too old')
    directory = Path(directory) if directory is not None else DIRECTORY
    for previous in directory.glob('????-??-??.json'):
        day = date.fromisoformat(previous.stem)
        if not timedelta(0) < now.date()-day <= timedelta(days=14):
            continue
        old = json.loads(previous.read_text(encoding='utf-8'))
        if not isinstance(old, dict):
            raise ValueError('civic bite archive is malformed')
        if (old.get('topicKey') == item['topicKey'] or
                any(s.get('kind') == 'news' and s.get('url') in urls for s in old.get('sources', []))):
            raise ValueError('civic bite repeats a topic or news original within fourteen days')
    return item


def render(item):
    day = date.fromisoformat(item['date'])
    lines = [TITLE, f'{day.year}년 {day.month}월 {day.day}일', '', item['title'], '',
             '📰 무슨 일이 있었나요?', '', item['news'], '', '⚖️ 사건의 쟁점', '']
    for number, point in zip(('①','②','③'), item['issues']):
        lines += [number + ' ' + point['title'], '', point['body'], '']
    lines += ['💬 오늘의 용어: ' + item['term']['name'], '', item['term']['explanation'], '',
              '🧮 예시로 이해하기', '', item['example'], '', '🏠 내 생활에서는', '', item['takeaway'], '']
    lines += [s['url'] for s in item['sources']]
    return '\n'.join(lines)


def read_item(now=None, directory=None):
    now = now or datetime.now(KST)
    directory = Path(directory) if directory is not None else DIRECTORY
    item = json.loads((directory / f'{now.date().isoformat()}.json').read_text(encoding='utf-8'))
    validate(item, now, directory)
    body = render(item)
    if not 700 <= len(body) <= 4000:
        raise ValueError('civic bite body must contain a complete, concise explanation')
    return item


def load_report(now=None, directory=None):
    try:
        return render(read_item(now, directory))
    except (OSError, ValueError, KeyError, TypeError):
        return EMPTY


def check_page(page, expected):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page, 'html.parser')
    nodes = soup.select('#ta-civicbite')
    if len(nodes) != 1 or nodes[0].get_text() != expected:
        raise ValueError('civic bite visible body mismatch')
    card = nodes[0].find_parent('section')
    if card.get('data-slot') != '20' or not card.find('h2').get_text().startswith('20. ' + TITLE):
        raise ValueError('civic bite fixed box identity mismatch')
    button = card.select_one('button.copy-btn')
    if not button or button.get('onclick') != "copySection('civicbite', this)":
        raise ValueError('civic bite copy button mismatch')
    match = re.search(r'window\.__content_civicbite = (.*?);</script>', str(card))
    if not match or json.loads(match.group(1)) != expected:
        raise ValueError('civic bite clipboard body mismatch')


def main():
    parser = argparse.ArgumentParser(description='Validate today\'s researched box 20; never sends messages')
    parser.add_argument('--html', type=Path)
    parser.add_argument('--url')
    args = parser.parse_args()
    body = render(read_item())
    if args.html:
        check_page(args.html.read_text(encoding='utf-8'), body)
    if args.url:
        import requests
        response = requests.get(args.url, timeout=30); response.raise_for_status()
        response.encoding = 'utf-8'
        check_page(response.text, body)
    print('PASS: box 20 date, sources, original topic, visible and clipboard contract')


if __name__ == '__main__':
    main()
