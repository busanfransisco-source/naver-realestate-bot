"""Recover missing box 19 in the current publishing run; never send messages."""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from apt_today_closings_fetch import (
    KST,
    WEEKDAY_EN,
    SourceBlocked,
    build_digest,
    fetch_page_html,
    parse_today_summary,
    summary_date,
)
from transaction_schedule import complete_today, production_day


def validate_summary(summary, today):
    if summary_date(summary) != today:
        raise ValueError('upstream source is not today; no relabelling')
    keys = ('totalCount', 'allTimeHighCount', 'preconstructedSaleCount',
            'oneHundredMillionClubAllTimeHighCount', 'oneHundredMillionClubCount')
    for key in keys:
        if type(summary.get(key)) is not int or summary[key] < 0:
            raise ValueError('upstream count missing or invalid: '+key)
    total, high = summary['totalCount'], summary['allTimeHighCount']
    if (high > total or summary['preconstructedSaleCount'] > total
            or summary['oneHundredMillionClubCount'] > total
            or summary['oneHundredMillionClubAllTimeHighCount'] > high):
        raise ValueError('upstream component count exceeds national total')
    regions = summary.get('sidoStats')
    if not isinstance(regions, list):
        raise ValueError('regional counts missing')
    for row in regions:
        if any(type(row.get(key)) is not int or row[key] < 0 for key in ('count', 'allTimeHighCount')):
            raise ValueError('invalid regional count')
        if row['allTimeHighCount'] > row['count']:
            raise ValueError('regional record highs exceed regional total')
    if sum(row['count'] for row in regions) != total or sum(row['allTimeHighCount'] for row in regions) != high:
        raise ValueError('regional and national totals disagree')
    highs = summary.get('allTimeHighTransactions') or []
    if len(highs) != high:
        raise ValueError('full record-high list is incomplete')


def check_today(directory=Path('.'), today=None):
    today = today or datetime.now(KST).date()
    if not production_day(today):
        return True  # An intentional non-production day does not need a source file.
    try:
        text = (Path(directory)/f'transactions-{today.isoformat()}.txt').read_text(encoding='utf-8')
    except OSError:
        return False
    return complete_today(text, today)


def restore_snapshot(today, directory):
    """Rebuild only from same-day official records corroborated by an intact copy."""
    from realestate_transactions_fetch import STATE_VERSION, build_digest as render
    from transaction_presale import state_status
    try:
        state = json.loads((directory / 'transactions-state.json').read_text(encoding='utf8'))
        day = today.isoformat()
        if (state.get('version') != STATE_VERSION or state.get('last_output_date') != day
                or datetime.fromisoformat(state['collected_at']).astimezone(KST).date() != today
                or day in (state.get('bootstrap_preserve_date'), state.get('preserve_output_date'))):
            return False
        rows = state['today_new_records']
        if not rows or not all(type(r['is_record']) is bool and type(r['is_presale']) is bool for r in rows):
            return False
        count = state.get('today_presale_count')
        if state_status(state) == 'ok' and (type(count) is not int or count < 0):
            return False
        body = render(today, rows, presale_status=state_status(state), presale_count=count).strip()
        if not complete_today(body, today):
            return False
        names = ['transactions.txt', f'transactions-{WEEKDAY_EN[today.weekday()]}.txt']
        if not any((directory / name).is_file() and
                   (directory / name).read_text(encoding='utf8').strip() == body for name in names):
            return False
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    (directory / f'transactions-{day}.txt').write_text(body + '\n', encoding='utf8')
    print('Restored box 19 from verified daily records and matching copy')
    return True


def recover(today, directory=Path('.'), fetch=fetch_page_html, sleeper=time.sleep, *, require_exact=False):
    if not production_day(today):
        print('Box 19 not produced on Sunday/Monday KST; no collection or output writes')
        return True
    directory = Path(directory)
    from transaction_presale import repair_outputs
    if check_today(directory, today) or restore_snapshot(today, directory):
        repair_outputs(today, directory)
    dated = directory / f'transactions-{today.isoformat()}.txt'
    try:
        content = dated.read_text(encoding='utf-8')
    except OSError:
        content = ''
    if complete_today(content, today):
        if '분양권/입주권 집계 미확인(비교 기준 미확보)' in content:
            from transaction_presale import supplement_direct
            supplement_direct(today, directory, content, fetch)
        print('Transactions already complete for', today, '; no duplicate collection')
        return True
    if require_exact:
        # The secondary summary only lists supply-pyeong winners. It cannot
        # recover missing exclusive-area trades. Hand off to the MOLIT job.
        print('Waiting for nationwide exclusive-area comparison')
        return False
    for attempt in range(2):
        try:
            summary = parse_today_summary(fetch())
            validate_summary(summary, today)
            source_day, content = build_digest(summary)
            if source_day != today or not complete_today(content, today):
                raise ValueError('generated source is incomplete')
            for filename in ('transactions.txt', f'transactions-{WEEKDAY_EN[today.weekday()]}.txt', dated.name):
                (directory / filename).write_text(content, encoding='utf-8')
            print('Recovered today transactions:', today, 'total', summary['totalCount'],
                  'record highs', summary['allTimeHighCount'])
            return True
        except SourceBlocked as error:
            print(f'Transaction source blocked (HTTP {error.status_code}); '
                  'no immediate retry; use the official nationwide recovery workflow')
            return False
        except Exception as error:
            print(f'Transaction recovery attempt {attempt+1}/2 failed: {type(error).__name__}: {error}')
            if attempt == 0:
                sleeper(3)
    print('No fresh verified source; previous files preserved for a later automatic retry')
    return False


def main():
    now = datetime.now(KST)
    if not production_day(now.date()):
        print('Box 19 not produced on Sunday/Monday KST')
        return True
    # Keep the existing publication window.
    if now.hour < 5:
        print('Before 05:00 KST source publication; recovery deferred')
        return True
    return recover(now.date(), require_exact=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    raise SystemExit(0 if (check_today() if args.check_only else main()) else 1)
