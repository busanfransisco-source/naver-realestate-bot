"""Box 19 is produced Tuesday through Saturday, using the KST calendar."""


import re
from datetime import date


def production_day(day: date) -> bool:
    return day.weekday() not in (6, 0)


def off_day_notice(day: date) -> str:
    return (f'{report_title(day)}\n\n'
            '일요일·월요일은 제작하지 않습니다.\n화요일~토요일에 업데이트됩니다.')


def report_title(day: date) -> str:
    return f'{day.month}/{day.day}({"월화수목금토일"[day.weekday()]}) 신규 등록 실거래가'


def complete_today(text: str, today: date) -> bool:
    """Both feeds show regional totals. Club records may precede the main list."""
    if not text.startswith(report_title(today) + '\n'):
        return False
    if not re.search(r'^분양권/입주권 (?:\d+(?:,\d{3})*건|집계 미확인\([^)\n]+\))$', text, re.MULTILINE):
        return False
    if any(x in text for x in ('수집 중', '집계 대기', '기준점 저장', '수집 실패')):
        return False
    rows = re.findall(r'^(\S+) (\d+(?:,\d{3})*)건 \(🔥(\d+(?:,\d{3})*)\)$', text, re.MULTILINE)
    if not rows or rows[0][0] != '전국' or len({r[0] for r in rows}) != len(rows):
        return False
    counts = [(int(n.replace(',', '')), int(h.replace(',', ''))) for _, n, h in rows]
    (total, highs), *regions = counts
    return (all(h <= n for n, h in counts)
            and total == sum(n for n, _ in regions)
            and highs == sum(h for _, h in regions)
            and highs == len(re.findall(r'^.+ 신고가🚀? [^\n]+/(?:전용)?평$', text, re.MULTILINE))
            and (total > 0 or '[지역별 실거래가]' in text or '새로 추가된' in text))


MIN_PUBLIC_HIGHS = 31


def low_volume(text: str, today: date) -> bool:
    """Do not treat missing or inconsistent collections as zero highs."""
    if not production_day(today) or not complete_today(text, today):
        return False
    count = re.search(r'^전국 [\d,]+건 \(🔥([\d,]+)\)$', text, re.MULTILINE)
    return bool(count and int(count[1].replace(',', '')) < MIN_PUBLIC_HIGHS)


def verify_body(text: str, today: date) -> bool:
    return complete_today(text, today) if production_day(today) else text == off_day_notice(today)
