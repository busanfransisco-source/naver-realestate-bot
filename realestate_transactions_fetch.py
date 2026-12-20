# -*- coding: utf-8 -*-
"""국토교통부 전국 아파트 실거래 원자료를 매일 비교해 신규 등록 요약을 만든다.

수집 대상은 계약일이 아니라 API에 새로 나타난 레코드다. 전날 스냅샷과
오늘 스냅샷을 비교하므로 컴퓨터가 꺼져 있어도 GitHub Actions에서 실행할 수 있다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import http.cookiejar
import io
import json
import os
import threading
import time
import http.client
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from transaction_region_order import population_order_key, region_heading
from transaction_area_format import approximate_pyeong_type


KST = timezone(timedelta(hours=9))
WEEKDAY_EN = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_KR_SHORT = ["월", "화", "수", "목", "금", "토", "일"]
STATE_PATH = Path("transactions-state.json")
DOWNLOAD_PAGE = "https://rt.molit.go.kr/pt/xls/xls.do?mobileAt="
DOWNLOAD_URL = "https://rt.molit.go.kr/pt/xls/ptXlsCSVDown.do"
APT_API_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
REGION_CODES_PATH = Path("transactions-region-codes.json")
STATE_VERSION = 6
# 법정 신고기한을 넘겨 늦게 반영되거나 정정되는 건도 놓치지 않도록
# 아파트는 최근 5개월을 다시 훑는다.
# 분양권/입주권은 국토부 전국 CSV가 허용하는 최근 30일을 확인한다.
APT_LOOKBACK_MONTHS = 5
API_MIN_INTERVAL_SECONDS = 0.55
API_REQUEST_TIMEOUT_SECONDS = 15
API_MAX_ATTEMPTS = 3
ONE_EOK_PER_PYEONG = 10_000  # 만원/평: 평당 1억원
_API_RATE_LOCK = threading.Lock()
_API_LAST_REQUEST_AT = 0.0

PROVINCE_SHORT = {
    "서울특별시": "서울",
    "부산광역시": "부산",
    "대구광역시": "대구",
    "인천광역시": "인천",
    "광주광역시": "광주",
    "대전광역시": "대전",
    "울산광역시": "울산",
    "세종특별자치시": "세종",
    "경기도": "경기",
    "강원특별자치도": "강원",
    "충청북도": "충북",
    "충청남도": "충남",
    "전북특별자치도": "전북",
    "전라남도": "전남",
    "경상북도": "경북",
    "경상남도": "경남",
    "제주특별자치도": "제주",
    "전남광주통합특별시": "광주·전남",
}


def download_form(today, thing_no="A"):
    return {
        "srhThingNo": thing_no,       # A: 아파트, E: 분양/입주권
        "srhDelngSecd": "1",       # 매매
        "srhAddrGbn": "1",         # 지번주소
        "srhLfstsSecd": "1",
        "sidoNm": "전체",
        "sggNm": "전체",
        "emdNm": "전체",
        "loadNm": "전체",
        "areaNm": "전체",
        "hsmpNm": "전체",
        "mobileAt": "",
        # 전국 파일은 최대 1개월 범위까지 내려받을 수 있다.
        "srhFromDt": (today - timedelta(days=30)).isoformat(),
        "srhToDt": today.isoformat(),
        "srhNewRonSecd": "",
        "srhSidoCd": "",
        "srhSggCd": "",
        "srhEmdCd": "",
        "srhRoadNm": "",
        "srhLoadCd": "",
        "srhHsmpCd": "",
        "srhArea": "",
        "srhFromAmount": "",
        "srhToAmount": "",
        "srhLrArea": "",
    }


def parse_government_csv(payload, property_type="아파트"):
    text = payload.decode("cp949")
    lines = text.splitlines()
    header_index = next(
        (index for index, line in enumerate(lines) if line.startswith('"NO","시군구"')),
        None,
    )
    if header_index is None:
        raise RuntimeError("국토부 CSV 머리글을 찾지 못했습니다")

    rows = []
    reader = csv.DictReader(io.StringIO("\n".join(lines[header_index:])))
    for raw in reader:
        cancellation = (raw.get("해제사유발생일") or "").strip()
        if not raw.get("단지명") or cancellation not in ("", "-"):
            continue
        deal_ym = (raw.get("계약년월") or "").strip()
        if len(deal_ym) != 6:
            continue
        try:
            area = float((raw.get("전용면적(㎡)") or "0").replace(",", ""))
            amount = int((raw.get("거래금액(만원)") or "0").replace(",", "").strip())
            price_per_pyeong = round(amount / (area / 3.3058)) if area else 0
        except ValueError:
            continue
        full_region = (raw.get("시군구") or "").strip()
        parts = full_region.split()
        if len(parts) >= 3 and parts[1].endswith("시") and parts[2].endswith("구"):
            region_name = " ".join(parts[:3])
        elif len(parts) >= 2:
            region_name = " ".join(parts[:2])
        else:
            region_name = full_region
        rows.append(
            {
                "region_name": region_name,
                "year": deal_ym[:4],
                "month": str(int(deal_ym[4:])),
                "day": str(int((raw.get("계약일") or "0").strip() or 0)),
                "dong": parts[-1] if len(parts) >= 2 else "",
                "jibun": (raw.get("번지") or "").strip(),
                "building_name": (raw.get("단지명") or "").strip(),
                "area": area,
                "floor": (raw.get("층") or "").strip(),
                "deal_amount": amount,
                "price_per_pyeong": price_per_pyeong,
                "build_year": (raw.get("건축년도") or "").strip(),
                "deal_type": (raw.get("거래유형") or "").strip(),
                "property_type": property_type,
                "is_presale": property_type != "아파트",
            }
        )
    if not rows:
        raise RuntimeError("국토부 전국 CSV에 정상 거래가 없습니다")
    return rows


def fetch_nationwide_transactions(today, thing_no="A", property_type="아파트"):
    """국토부 공개시스템에서 전국 최근 31일 계약분을 한 파일로 받는다."""
    cookies = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer": DOWNLOAD_PAGE,
    }
    opener.open(urllib.request.Request(DOWNLOAD_PAGE, headers=headers), timeout=45).read()
    body = urllib.parse.urlencode(download_form(today, thing_no)).encode("utf-8")
    request = urllib.request.Request(DOWNLOAD_URL, data=body, headers=headers)
    with opener.open(request, timeout=180) as response:
        payload = response.read()
    return parse_government_csv(payload, property_type)


def api_months(today, count=2):
    months = []
    cursor = today.replace(day=1)
    for _ in range(count):
        months.append(cursor.strftime("%Y%m"))
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    return list(reversed(months))


def parse_api_page(payload, page_no):
    """Check the raw page before filtering cancelled deals."""
    root = ET.fromstring(payload)
    result = root.findtext(".//resultCode")
    if result not in ("00", "000"):
        if result in (None, "01", "02", "04", "05"):
            raise ET.ParseError("missing or transient API response")
        raise RuntimeError("Government API rejected request")
    total = (root.findtext(".//totalCount") or "").strip()
    if not total.isdecimal():
        raise ET.ParseError("invalid nationwide API total")
    total = int(total)
    page = (root.findtext(".//pageNo") or "").strip()
    if (page or page_no > 1) and page != str(page_no):
        raise ET.ParseError("wrong nationwide API page")
    items = root.findall(".//item")
    expected = min(1000, total - (page_no - 1) * 1000)
    if len(items) != expected:
        raise ET.ParseError("incomplete nationwide API page")
    return total, items


def api_request(api_url, service_key, region_code, year_month, page_no):
    global _API_LAST_REQUEST_AT
    params = urllib.parse.urlencode(
        {
            "serviceKey": service_key,
            "LAWD_CD": region_code,
            "DEAL_YMD": year_month,
            "pageNo": page_no,
            "numOfRows": 1000,
        }
    )
    request = urllib.request.Request(
        f"{api_url}?{params}",
        headers={"User-Agent": "Mozilla/5.0 naver-realestate-bot/1.0"},
    )
    last_error = None
    for attempt in range(API_MAX_ATTEMPTS):
        try:
            # 공공데이터 서버의 초당 호출 제한을 넘지 않도록 요청 시작을 간격화한다.
            with _API_RATE_LOCK:
                wait = API_MIN_INTERVAL_SECONDS - (time.monotonic() - _API_LAST_REQUEST_AT)
                if wait > 0:
                    time.sleep(wait)
                _API_LAST_REQUEST_AT = time.monotonic()
            with urllib.request.urlopen(request, timeout=API_REQUEST_TIMEOUT_SECONDS) as response:
                return parse_api_page(response.read(), page_no)
        except Exception as exc:
            if not transient_api_error(exc) and getattr(exc, "code", None) != 429:
                raise RuntimeError(f"{region_code}/{year_month}/{page_no}: request rejected") from None
            last_error = exc
            if attempt == API_MAX_ATTEMPTS - 1:
                break
            if getattr(exc, "code", None) == 429:
                time.sleep(5 * (attempt + 1))
            else:
                time.sleep(2 ** attempt)
    if getattr(last_error, "code", None) == 429:
        raise RuntimeError("API rate limit persisted after bounded retries") from None
    raise RuntimeError(f"{region_code}/{year_month}/{page_no}: {type(last_error).__name__}") from last_error


def parse_api_item(item, region_name, property_type="아파트"):
    get = lambda tag: (item.findtext(tag) or "").strip()
    if get("cdealDay"):
        return None
    try:
        area = float(get("excluUseAr") or 0)
        amount = int(get("dealAmount").replace(",", ""))
    except ValueError:
        return None
    if not get("aptNm") or not amount:
        return None
    return {
        "region_name": region_name,
        "year": get("dealYear"),
        "month": str(int(get("dealMonth") or 0)),
        "day": str(int(get("dealDay") or 0)),
        "dong": get("umdNm"),
        "jibun": get("jibun"),
        "building_name": get("aptNm"),
        "area": area,
        "floor": get("floor"),
        "deal_amount": amount,
        "price_per_pyeong": round(amount / (area / 3.3058)) if area else 0,
        "build_year": get("buildYear"),
        "deal_type": get("dealingGbn"),
        "property_type": property_type,
        "is_presale": property_type != "아파트",
    }


def fetch_api_region_month(
    service_key,
    api_url,
    region_code,
    region_name,
    year_month,
    property_type="아파트",
):
    rows = []
    page_no = 1
    initial_total = None
    while True:
        total_count, items = api_request(api_url, service_key, region_code, year_month, page_no)
        if initial_total is not None and total_count != initial_total:
            raise ET.ParseError("total changed during pagination")
        initial_total = total_count
        for item in items:
            parsed = parse_api_item(item, region_name, property_type)
            if parsed:
                rows.append(parsed)
            elif not (item.findtext("cdealDay") or "").strip():
                raise ET.ParseError("invalid active transaction")
        if page_no * 1000 >= total_count:
            return rows
        page_no += 1


def transient_api_error(exc):
    cause = exc.__cause__ or exc
    status = getattr(cause, "code", None)
    return status in (408, 500, 502, 503, 504) or (
        status is None and isinstance(cause, (OSError, ET.ParseError, http.client.IncompleteRead))
    )


def fetch_nationwide_api(today, service_key, workers=8):
    regions = json.loads(REGION_CODES_PATH.read_text(encoding="utf-8"))
    jobs = []
    for code, name in regions.items():
        jobs.extend(
            (APT_API_URL, code, name, month, "아파트")
            for month in api_months(today, APT_LOOKBACK_MONTHS)
        )
    # Probe different regions/months. Keep failed probes in the full job list.
    for job in (jobs[0], jobs[len(jobs)//2], jobs[-1]):
        try:
            rows = fetch_api_region_month(service_key, *job)
        except Exception as exc:
            if not transient_api_error(exc):
                raise
            print(f"사전 요청 일시 실패: {job[1]}/{job[3]}", flush=True)
            continue
        jobs.remove(job)
        print(f"공공데이터 API 사전 확인 완료: {job[1]}/{job[3]}", flush=True)
        break
    else:
        raise RuntimeError("전국 API 사전 요청 모두 실패")
    # Interleave disconnected requests with other regions instead of restarting
    # the nationwide scan. All passes share the same request rate limiter.
    delays = (5, 15, 30, 60)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending = jobs
        for attempt in range(len(delays) + 1):
            futures = {executor.submit(fetch_api_region_month, service_key, *job): job
                       for job in pending}
            pending = []
            for future in as_completed(futures):
                job = futures[future]
                try:
                    rows.extend(future.result())
                except Exception as exc:
                    cause = exc.__cause__ or exc
                    if not transient_api_error(exc):
                        for other in futures:
                            other.cancel()
                        raise RuntimeError(f"전국 API 중단 {job[1]}/{job[3]}: {type(cause).__name__}") from None
                    pending.append(job)
            if not pending:
                break
            print(f"전국 API {attempt+1}차: {len(futures)}개 중 {len(pending)}개 미완료", flush=True)
            if len(pending) == len(futures) and len(futures) >= 100:
                break  # confirmed wide outage; do not repeat a whole batch
            if attempt < len(delays):
                pending.reverse()
                time.sleep(delays[attempt])
        if pending:
            raise RuntimeError(f"전국 API 일부 지역 실패 {len(pending)}/{len(jobs)+1}")
    if not rows:
        raise RuntimeError("국토부 전국 API에 정상 거래가 없습니다")
    return rows


def base_signature(row):
    fields = [
        row.get("region_name"),
        row.get("year"),
        row.get("month"),
        row.get("day"),
        row.get("dong"),
        row.get("jibun"),
        row.get("building_name"),
        round(float(row.get("area") or 0), 4),
        str(row.get("floor") or ""),
        int(row.get("deal_amount") or 0),
        str(row.get("property_type") or "아파트"),
    ]
    raw = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def tokenized_rows(rows):
    """내용이 완전히 같은 복수 거래도 개수를 잃지 않도록 번호를 붙인다."""
    ordered = sorted(rows, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
    counts = Counter()
    result = {}
    for row in ordered:
        signature = base_signature(row)
        counts[signature] += 1
        result[f"{signature}:{counts[signature]}"] = row
    return result


def complex_area_key(row):
    area = round(float(row.get("area") or 0), 2)
    raw = "|".join(
        [
            str(row.get("region_name") or ""),
            str(row.get("dong") or ""),
            str(row.get("building_name") or ""),
            f"{area:.2f}",
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def classify_records(new_rows, history_max):
    classified = []
    for row in new_rows:
        item = dict(row)
        prior_max = history_max.get(complex_area_key(row))
        price = int(row.get("deal_amount") or 0)
        # 기준일 이전에 본 동일 단지·동일 면적 거래가 있어야만 신고가로 판정한다.
        item["is_record"] = (
            not item.get("is_presale")
            and prior_max is not None
            and price > int(prior_max)
        )
        classified.append(item)
    return classified


def update_history_max(history_max, rows):
    result = dict(history_max)
    for row in rows:
        key = complex_area_key(row)
        price = int(row.get("deal_amount") or 0)
        result[key] = max(int(result.get(key, 0)), price)
    return result


def short_region(row):
    full = str(row.get("region_name") or "")
    province = full.split()[0] if full else "기타"
    return PROVINCE_SHORT.get(province, province)


def district_name(row):
    parts = str(row.get("region_name") or "").split()
    # CSV의 시군구 값 끝에는 법정동이 붙을 수 있으므로 먼저 제거한다.
    if len(parts) >= 3 and parts[-1].endswith(("동", "읍", "면", "리", "가")):
        parts = parts[:-1]
    if len(parts) >= 3 and parts[1].endswith("시") and parts[2].endswith("구"):
        city = parts[1].removesuffix("시")
        district = parts[2].removesuffix("구")
        return f"{city}{district}"
    return parts[1] if len(parts) >= 2 else (parts[-1] if parts else str(row.get("dong") or ""))


def format_eok(amount_manwon):
    amount = int(amount_manwon or 0)
    if amount >= 10000:
        eok = amount / 10000
        text = f"{eok:.2f}".rstrip("0").rstrip(".")
        return f"{text}억"
    return f"{amount:,}만"


def format_per_pyeong(value):
    value = int(value or 0)
    if value >= ONE_EOK_PER_PYEONG:
        text = f"{value / ONE_EOK_PER_PYEONG:.2f}".rstrip("0").rstrip(".")
        return f"{text}억/전용평"
    if value >= 1000:
        text = f"{value / 1000:.1f}".rstrip("0").rstrip(".")
        return f"{text}천/전용평"
    return f"{value:,}만/전용평"


def format_transaction(row):
    area_pyeong = approximate_pyeong_type(row.get("area"))
    area_label = f"약{area_pyeong}평형" if area_pyeong else "면적 확인 중"
    is_one_eok_club = int(row.get("price_per_pyeong") or 0) >= ONE_EOK_PER_PYEONG
    if row.get("is_record"):
        record = " 신고가🚀" if is_one_eok_club else " 신고가"
    else:
        record = ""
    return (
        f"{district_name(row):<6}  {row.get('building_name', '')} "
        f"{area_label} {format_eok(row.get('deal_amount'))}{record} "
        f"{format_per_pyeong(row.get('price_per_pyeong'))}"
    )


def record_display_sort_key(row):
    """신고가를 지정 지역순으로 묶고, 지역 안에서는 거래가 내림차순으로 정렬한다."""
    return (
        population_order_key(short_region(row)),
        -int(row.get("deal_amount") or 0),
        str(row.get("building_name") or ""),
    )


def build_digest(today, records, *, presale_status='ok', presale_count=None):
    records = list(records)
    if presale_count is None:
        presale_count = sum(1 for row in records if row.get("is_presale"))
    records = [row for row in records if not row.get('is_presale')]
    from transaction_presale import count_line
    record_highs = [row for row in records if row.get("is_record")]
    one_eok_club = [
        row for row in records
        if int(row.get("price_per_pyeong") or 0) >= ONE_EOK_PER_PYEONG
    ]
    one_eok_record_highs = [row for row in one_eok_club if row.get("is_record")]
    one_eok_regular = [row for row in one_eok_club if not row.get("is_record")]
    lines = [
        f"{today.month}/{today.day}({WEEKDAY_KR_SHORT[today.weekday()]}) 신규 등록 실거래가",
        "",
        f"전국 {len(records):,}건 (🔥{len(record_highs):,})",
        "",
        count_line(presale_count, presale_status),
        f"🚀 1억클럽 신고가 {len(one_eok_record_highs):,}건",
        f"💎 1억클럽 {len(one_eok_regular):,}건",
        "",
        "※ 평형은 전용면적 기반 통상형 추정치(59㎡≈26평형, 84㎡≈34평형), 평당가는 전용면적 기준",
    ]
    if not records:
        lines.extend(["", "전날 저장본과 비교해 새로 추가된 아파트 거래가 없습니다."
                      if presale_count else "전날 저장본과 비교해 새로 추가된 거래가 없습니다."])
        return "\n".join(lines)

    by_region = defaultdict(list)
    for row in records:
        by_region[short_region(row)].append(row)
    ranked_regions = sorted(by_region.items(), key=lambda item: population_order_key(item[0]))
    lines.extend(["", "[지역별 실거래가]"])
    for region, region_rows in ranked_regions:
        highs = sum(1 for row in region_rows if row.get("is_record"))
        lines.append(f"{region} {len(region_rows):,}건 (🔥{highs:,})")

    if one_eok_club:
        lines.extend(["", "[1억 클럽]"])
        for row in sorted(
            one_eok_club,
            key=lambda x: (
                int(x.get("price_per_pyeong") or 0),
                int(x.get("deal_amount") or 0),
            ),
            reverse=True,
        ):
            lines.append(format_transaction(row))

    ordinary_record_highs = [
        row for row in record_highs
        if int(row.get("price_per_pyeong") or 0) < ONE_EOK_PER_PYEONG
    ]
    if ordinary_record_highs:
        lines.extend(["", "[주요 신고가]"])
        current_region = None
        for row in sorted(ordinary_record_highs, key=record_display_sort_key):
            row_region = short_region(row)
            if row_region != current_region:
                lines.extend(["", region_heading(row_region)])
                current_region = row_region
            lines.append(format_transaction(row))

    featured = sorted(
        (
            row for row in records
            if not row.get("is_record")
            and int(row.get("price_per_pyeong") or 0) < ONE_EOK_PER_PYEONG
        ),
        key=lambda x: (int(x.get("price_per_pyeong") or 0), int(x.get("deal_amount") or 0)),
        reverse=True,
    )[:3]
    if featured:
        lines.extend(["", "[눈에 띄는 거래]"])
        lines.extend(format_transaction(row) for row in featured)
    return "\n".join(lines)


def write_outputs(today, content):
    weekday = WEEKDAY_EN[today.weekday()]
    for path in (
        Path("transactions.txt"),
        Path(f"transactions-{weekday}.txt"),
        Path(f"transactions-{today.isoformat()}.txt"),
    ):
        path.write_text(content.rstrip() + "\n", encoding="utf-8")


def already_collected_today(today):
    """오늘 정상 산출물이 이미 저장됐으면 반복 예약 수집을 건너뛴다."""
    if not STATE_PATH.exists():
        return False
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        content = Path("transactions.txt").read_text(encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    from transaction_schedule import complete_today
    return (
        state.get("version") == STATE_VERSION
        and state.get("last_output_date") == today.isoformat()
        and complete_today(content, today)
    )


def collect_transaction_rows(today, service_key):
    """아파트 API가 성공하면 보조 분양권 CSV 장애로 결과 전체를 버리지 않는다."""
    auxiliary_complete = True
    presale_status = 'ok'
    if service_key:
        rows = fetch_nationwide_api(today, service_key)
        try:
            from transaction_presale import fetch_rows
            rows.extend(fetch_rows(today))
            source_name = "국토교통부 공공데이터 API + 실거래가 공개시스템 전국 CSV"
        except Exception as exc:
            from transaction_presale import failure_status
            presale_status = failure_status(exc)
            auxiliary_complete = False
            source_name = "국토교통부 공공데이터 API (분양권 CSV 일시 실패)"
            print(f"분양권/입주권 보조 수집 실패: {presale_status} - 아파트 신고가는 계속 발행합니다")
    else:
        rows = fetch_nationwide_transactions(today)
        source_name = "국토교통부 실거래가 공개시스템 전국 CSV"
        auxiliary_complete = False
        presale_status = 'failed'
    return rows, source_name, auxiliary_complete, presale_status


def seen_tokens_for_state(current_tokens, previous_tokens, auxiliary_complete):
    """보조 자료가 실패한 날에는 기존 토큰을 보존해 다음 성공 때 중복 집계하지 않는다."""
    tokens = set(current_tokens)
    if not auxiliary_complete:
        tokens.update(previous_tokens)
    return sorted(tokens)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--presale-payload', type=date.fromisoformat)
    parser.add_argument('--refresh-presale-only', action='store_true')
    parser.add_argument(
        "--skip-if-collected-today",
        action="store_true",
        help="오늘 정상 산출물이 있으면 API 호출 없이 종료합니다.",
    )
    args = parser.parse_args(argv)
    from transaction_schedule import production_day
    now = datetime.now(KST)
    today = now.date()
    if not production_day(today):
        print('Box 19 not produced on Sunday/Monday KST; source and comparison state preserved')
        return
    if args.presale_payload:
        from transaction_presale import fetch_payload
        sys.stdout.write(json.dumps(fetch_payload(args.presale_payload), ensure_ascii=False))
        return
    if args.refresh_presale_only:
        from transaction_presale import refresh
        refresh(today)
        return
    if args.skip_if_collected_today and already_collected_today(today):
        print(f"{today.isoformat()} 실거래가 수집이 이미 완료되어 건너뜁니다")
        return
    service_key = os.environ.get("MOLIT_API_KEY", "").strip()
    rows, source_name, auxiliary_complete, presale_status = collect_transaction_rows(today, service_key)
    current = tokenized_rows(rows)

    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    else:
        state = {}
    presale_baseline_date = state.get('presale_baseline_date')
    presale_baseline_started_date = state.get('presale_baseline_started_date')
    if auxiliary_complete:
        if (presale_baseline_date not in ((today-timedelta(days=1)).isoformat(), today.isoformat())
                or presale_baseline_started_date == today.isoformat()):
            presale_status = 'baseline_pending'
            presale_baseline_started_date = today.isoformat()
        presale_baseline_date = today.isoformat()
    previous_version = state.get("version")
    if previous_version not in (4, 5, STATE_VERSION):
        state = {}
    previous_tokens = set(state.get("seen_tokens", []))
    carried_presale_count = (state.get('today_presale_count')
                             if state.get('last_output_date') == today.isoformat() else None)
    verified_presale_count = (carried_presale_count + sum(bool(current[token].get('is_presale'))
                               for token in current.keys()-previous_tokens)
                              if type(carried_presale_count) is int else None)
    history_max = state.get("history_max", {})
    bootstrap_preserve_date = state.get("bootstrap_preserve_date")

    preserve_output_date = state.get("preserve_output_date")
    if previous_version in (4, 5):
        # 분양권을 포함한 새 기준으로 바꾸는 첫 실행에서는 기존 거래를 오늘 신규로
        # 오인하지 않는다. 이미 게시된 오늘 요약은 그대로 두고 비교 기준만 교체한다.
        today_records = []
        preserve_output_date = today.isoformat()
        print("공식 실거래 비교 기준을 교체하고 오늘 게시된 요약은 유지합니다")
    elif previous_tokens:
        newly_seen = [current[token] for token in current.keys() - previous_tokens]
        classified = classify_records(newly_seen, history_max)
        if preserve_output_date == today.isoformat():
            existing = state.get("today_new_records", [])
            merged = tokenized_rows([*existing, *classified])
            today_records = list(merged.values())
            print("오늘 확인된 요약은 유지하고 새 거래만 내부 기준에 합칩니다")
        elif bootstrap_preserve_date == today.isoformat():
            # 첫날 사용자가 확인한 집계를 그날의 추가 실행이 0건으로 덮지 않는다.
            today_records = []
            print("첫날 검증 집계를 유지하고 비교 기준만 갱신합니다")
        elif state.get("last_output_date") == today.isoformat():
            existing = state.get("today_new_records", [])
            merged = tokenized_rows([*existing, *classified])
            today_records = list(merged.values())
            write_outputs(today, build_digest(today, today_records, presale_status=presale_status,
                                             presale_count=verified_presale_count))
        else:
            today_records = classified
            write_outputs(today, build_digest(today, today_records, presale_status=presale_status,
                                             presale_count=verified_presale_count))
    else:
        # 첫날은 기준점만 만든다. 이미 오늘 검증된 수동 집계가 있으면 덮어쓰지 않는다.
        today_records = []
        existing_path = Path("transactions.txt")
        expected_title = f"{today.month}/{today.day}({WEEKDAY_KR_SHORT[today.weekday()]})"
        if not existing_path.exists() or expected_title not in existing_path.read_text(encoding="utf-8"):
            content = "\n".join(
                [
                    f"{expected_title} 신규 등록 실거래가",
                    "",
                    "전국 비교 기준 데이터 저장을 완료했습니다.",
                    "다음 수집부터 새로 등록된 거래만 자동 집계합니다.",
                ]
            )
            write_outputs(today, content)
        print(f"첫 수집 기준점 저장: {len(current):,}건")
        bootstrap_preserve_date = today.isoformat()

    state = {
        "version": STATE_VERSION,
        "source": source_name,
        "auxiliary_complete": auxiliary_complete,
        "presale_status": presale_status,
        "presale_baseline_date": presale_baseline_date,
        "presale_baseline_started_date": presale_baseline_started_date,
        "today_presale_count": (verified_presale_count if verified_presale_count is not None else
                                sum(bool(row.get('is_presale')) for row in today_records))
                               if presale_status == 'ok' else carried_presale_count,
        "collected_at": now.isoformat(timespec="seconds"),
        "contract_date_range": [
            (today - timedelta(days=30)).isoformat(),
            today.isoformat(),
        ],
        "seen_tokens": seen_tokens_for_state(
            current, previous_tokens, auxiliary_complete
        ),
        "history_max": update_history_max(history_max, rows),
        "last_output_date": today.isoformat(),
        "today_new_records": today_records,
        "bootstrap_preserve_date": bootstrap_preserve_date,
        "preserve_output_date": preserve_output_date,
    }
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"전국 아파트 실거래 수집 완료: {len(rows):,}건, 신규 {len(today_records):,}건")


if __name__ == "__main__":
    main()
