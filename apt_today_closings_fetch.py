# -*- coding: utf-8 -*-
"""apt.today의 당일 05시 실거래 집계를 링크 없이 브리핑 문장으로 만든다."""

from __future__ import annotations

import html as html_lib
import json
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from transaction_area_format import approximate_pyeong_type
from transaction_region_order import population_order_key, region_heading
from transaction_presale import count_line


KST = timezone(timedelta(hours=9))
WEEKDAY_EN = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_KR_SHORT = ["월", "화", "수", "목", "금", "토", "일"]
SOURCE_URL = "https://apt.today/closings"
READER_URL = "https://r.jina.ai/https://apt.today/closings"


class SourceBlocked(RuntimeError):
    """Explicit source restriction; do not retry or try another transport."""

    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__(f"실거래 원자료 서버 접근 제한 (HTTP {status_code})")


def blocked_status(error):
    """Recognize both urllib and requests-style HTTP exceptions safely."""
    response = getattr(error, "response", None)
    for status in (getattr(response, "status_code", None),
                   getattr(error, "status_code", None), getattr(error, "code", None)):
        if status in (403, 429):
            return status
    return None


def fetch_page_html():
    errors = []

    # apt.today 원본을 크롬과 같은 방식으로 직접 읽는다. 일반 urllib 요청은
    # 사이트 보호 장치에서 429/403으로 차단될 수 있어 브라우저 지문을 사용한다.
    try:
        from curl_cffi import requests

        response = requests.get(SOURCE_URL, impersonate="chrome", timeout=30)
        if response.status_code in (403, 429):
            raise SourceBlocked(response.status_code)
        response.raise_for_status()
        payload = response.text
        if "vercel security checkpoint" in payload.lower():
            raise SourceBlocked(403)
        if "todaySummary" in payload:
            return payload
        errors.append("원본 페이지에 todaySummary 없음")
    except SourceBlocked:
        # A protection response is not a transient parse failure. Respect it and
        # let the existing official nationwide collector handle recovery.
        raise
    except Exception as exc:
        status = blocked_status(exc)
        if status is not None:
            raise SourceBlocked(status) from exc
        errors.append(f"원본 직접 수집 실패: {exc}")

    # 원본 직접 수집이 일시적으로 막힐 때만 Reader를 보조 경로로 사용한다.
    request = urllib.request.Request(
        READER_URL,
        headers={
            "User-Agent": "Mozilla/5.0 naver-realestate-bot/1.0",
            "X-Return-Format": "html",
            "X-Timeout": "20",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8")
        if "todaySummary" in payload:
            return payload
        errors.append("Reader 페이지에 todaySummary 없음")
    except Exception as exc:
        status = blocked_status(exc)
        if status is not None:
            raise SourceBlocked(status) from exc
        errors.append(f"Reader 수집 실패: {exc}")

    raise RuntimeError("당일 실거래 집계를 읽지 못했습니다: " + " | ".join(errors))


def decode_next_payloads(page_html):
    decoded = []
    pattern = re.compile(
        r"self\.__next_f\.push\(\[1,(\"(?:\\.|[^\"\\])*\")\]\)",
        re.DOTALL,
    )
    for match in pattern.finditer(html_lib.unescape(page_html)):
        try:
            decoded.append(json.loads(match.group(1)))
        except json.JSONDecodeError:
            continue
    return decoded


def extract_json_object(text, key):
    marker = f'"{key}":'
    start = text.find(marker)
    if start < 0:
        return None
    start = text.find("{", start + len(marker))
    if start < 0:
        return None

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start : index + 1])
    raise RuntimeError(f"{key} 데이터의 끝을 찾지 못했습니다")


def parse_today_summary(page_html):
    for payload in decode_next_payloads(page_html):
        summary = extract_json_object(payload, "todaySummary")
        if summary is not None:
            return summary
    raise RuntimeError("당일 실거래 집계 원자료를 해석하지 못했습니다")


def format_eok(amount_manwon):
    amount = int(amount_manwon or 0)
    if amount >= 10000:
        text = f"{amount / 10000:.2f}".rstrip("0").rstrip(".")
        return f"{text}억"
    return f"{amount:,}만원"


def format_per_pyeong(amount_manwon, supply_pyeong):
    if not supply_pyeong:
        return "평당가 확인 중"
    value = round(int(amount_manwon or 0) / float(supply_pyeong))
    if value >= 10000:
        text = f"{value / 10000:.2f}".rstrip("0").rstrip(".")
        return f"{text}억/평"
    if value >= 1000:
        text = f"{value / 1000:.1f}".rstrip("0").rstrip(".")
        return f"{text}천/평"
    return f"{value / 1000:.1f}".rstrip("0").rstrip(".") + "천/평"


def district_label(transaction):
    sido = (transaction.get("sido") or {}).get("shortName", "")
    sigungu = transaction.get("sigungu") or {}
    short = sigungu.get("shortName") or sigungu.get("name") or ""
    parent = (sigungu.get("parentSigungu") or {}).get("name", "").removesuffix("시")
    if sido == "서울":
        return sigungu.get("name") or short
    if parent:
        return f"{parent}{short}"
    if sido in {"부산", "대구", "인천", "광주", "대전", "울산"}:
        return f"{sido}{short}"
    return short or sido


def format_transaction(transaction):
    supply_pyeong = (transaction.get("type") or {}).get("supplyPY")
    if supply_pyeong:
        area_label = f"{supply_pyeong}평형"
    else:
        area = float(transaction.get("exclusiveArea") or 0)
        supply_pyeong = approximate_pyeong_type(area)
        area_label = f"약{supply_pyeong}평형" if supply_pyeong else "면적 확인 중"
    marker = ""
    if transaction.get("isPYAllTimeHigh"):
        marker = " 신고가"
    elif transaction.get("isAllTimeHigh"):
        marker = " 타입 신고가⭐"
    return (
        f"{district_label(transaction):<7} "
        f"{transaction.get('danjiName', '')} {area_label} "
        f"{format_eok(transaction.get('amount'))}{marker} "
        f"{format_per_pyeong(transaction.get('amount'), supply_pyeong)}"
    )


def transaction_region_name(transaction):
    name = (transaction.get("sido") or {}).get("shortName", "") or "기타"
    if name in {"광주", "전남", "전남광주통합"}:
        return "광주·전남"
    return name


def record_display_sort_key(transaction):
    """신고가를 지정 지역순으로 묶고, 지역 안에서는 거래가 내림차순으로 정렬한다."""
    return (
        population_order_key(transaction_region_name(transaction)),
        -int(transaction.get("amount") or 0),
        str(transaction.get("danjiName") or ""),
    )


def summary_date(summary):
    since = str(summary.get("since") or "").replace("Z", "+00:00")
    return datetime.fromisoformat(since).astimezone(KST).date()


def direct_group(row):
    size = (row.get("type") or {}).get("supplyPY") or approximate_pyeong_type(row.get("exclusiveArea"))
    return (transaction_region_name(row), district_label(row),
            "".join(row.get("danjiName", "").split()), str(size))


def unique_direct(rows):
    selected = {}
    for row in rows:
        key = direct_group(row)
        if key not in selected or row["amount"] > selected[key]["amount"]:
            selected[key] = row
    return list(selected.values())


def build_digest(summary):
    target_date = summary_date(summary)
    total = int(summary.get("totalCount") or 0)
    record_count = int(summary.get("allTimeHighCount") or 0)
    highlights = summary.get("highlightTransactions") or []
    raw = summary.get("allTimeHighTransactions") or [r for r in highlights if r.get("isPYAllTimeHigh")]
    record_highs = unique_direct(raw)
    kept_ids = {id(r) for r in record_highs}
    removed = []
    for row in raw:
        if id(row) in kept_ids:
            kept_ids.remove(id(row))
        else:
            removed.append(row)
    record_count -= len(removed)
    club_highs = int(summary.get("oneHundredMillionClubAllTimeHighCount") or 0)
    club_highs -= sum(1 for r in removed if (r.get("type") or {}).get("supplyPY")
                      and r["amount"] >= float(r["type"]["supplyPY"]) * 10000)
    presale_count = summary.get("preconstructedSaleCount")
    lines = [
        f"{target_date.month}/{target_date.day}({WEEKDAY_KR_SHORT[target_date.weekday()]}) 신규 등록 실거래가",
        "",
        f"전국 {total:,}건 (🔥{record_count:,})",
        count_line(presale_count),
        f"🚀 1억클럽 신고가 {max(0, club_highs):,}건",
        f"💎 1억클럽 {int(summary.get('oneHundredMillionClubCount') or 0):,}건",
        "",
        "[지역별 실거래가]",
    ]
    region_stats = []
    for region in summary.get("sidoStats") or []:
        name = region.get("sidoShortName") or region.get("sidoName") or "기타"
        if name == "전남광주통합":
            name = "광주·전남"
        cleared = sum(transaction_region_name(row) == name for row in removed)
        region_stats.append((name, dict(region, allTimeHighCount=int(region.get("allTimeHighCount") or 0) - cleared)))

    for name, region in sorted(region_stats, key=lambda item: population_order_key(item[0])):
        lines.append(
            f"{name} {int(region.get('count') or 0):,}건 "
            f"(🔥{int(region.get('allTimeHighCount') or 0):,})"
        )

    if record_highs:
        lines.extend(["", "[주요 신고가]"])
        current_region = None
        for row in sorted(record_highs, key=record_display_sort_key):
            row_region = transaction_region_name(row)
            if row_region != current_region:
                lines.extend(["", region_heading(row_region)])
                current_region = row_region
            lines.append(format_transaction(row))

    record_ids = {direct_group(row) for row in record_highs}
    featured = [
        row
        for row in unique_direct(highlights)
        if direct_group(row) not in record_ids and not row.get("isPYAllTimeHigh")
    ][:7]
    if featured:
        lines.extend(["", "[눈에 띄는 거래]"])
        lines.extend(format_transaction(row) for row in featured)
    return target_date, "\n".join(lines) + "\n"


def write_outputs(target_date, content):
    weekday = WEEKDAY_EN[target_date.weekday()]
    for path in (
        Path("transactions.txt"),
        Path(f"transactions-{weekday}.txt"),
        Path(f"transactions-{target_date.isoformat()}.txt"),
    ):
        path.write_text(content, encoding="utf-8")


def main():
    from transaction_schedule import production_day
    today = datetime.now(KST).date()
    if not production_day(today):
        print('Box 19 not produced on Sunday/Monday KST; no source request or output writes')
        return
    summary = parse_today_summary(fetch_page_html())
    target_date, content = build_digest(summary)
    if target_date != today:
        raise RuntimeError(
            f"당일 05시 집계가 아직 갱신되지 않았습니다: 화면 {target_date}, 오늘 {today}"
        )
    write_outputs(target_date, content)
    print(
        f"05시 실거래 집계 완료: 전국 {summary.get('totalCount', 0):,}건, "
        f"신고가 {summary.get('allTimeHighCount', 0):,}건, "
        + count_line(summary.get('preconstructedSaleCount'))
    )


if __name__ == "__main__":
    main()
