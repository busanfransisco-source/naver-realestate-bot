"""Apartment trade maxima by complex and exact exclusive area, in 만원."""
import calendar
import csv
import gzip
import hashlib
import json
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

from decimal import Decimal

INDEX = Path(__file__).with_name("apartment-highs-200601-202607.json.gz")


AREA_BASIS = "exclusive-m2-v1"


def exact_area(value):
    area = Decimal(str(value))
    if not area.is_finite() or area <= 0:
        raise ValueError("Invalid exclusive area")
    return format(area.normalize(), "f")


def group(row):
    return ("".join((row["region_name"] + row.get("dong", "")).split()),
            "".join(row["building_name"].split()), exact_area(row["area"]))


def price_keys(address, name, size, lot, built):
    # Also check the parcel and construction year to catch renamed complexes.
    prefix = "".join(address.split()) + "|m2:" + exact_area(size) + "|"
    yield hashlib.sha256((prefix + "n:" + "".join(name.split())).encode()).hexdigest()[:24]
    if lot and lot not in ("-", "0") and built and str(built).isdigit():
        yield hashlib.sha256((prefix + "l:" + str(lot) + "|" + str(built)).encode()).hexdigest()[:24]


def keys(row):
    return price_keys(*group(row), row.get("jibun", ""), row.get("build_year", ""))


def trade_id(address, lot, name, area, ym, day, price, floor):
    return (" ".join(address.split()), lot, name, round(float(area), 4), ym, int(day), price, floor)


def signature(row):
    return trade_id(row["region_name"] + " " + row["dong"], row["jibun"], row["building_name"],
                    row["area"], f"{row['year']}{int(row['month']):02}", row["day"],
                    row["deal_amount"], row["floor"])


def merge(highs, other):
    for k, value in other.items():
        if value > highs.get(k, 0):
            highs[k] = value


def monthly(path, end, exclude=None):
    """Validate the nationwide export before removing cancellations and today's batch."""
    highs = {}
    count = cancelled = 0
    with path.open(encoding="cp949", newline="") as f:
        reader = csv.reader(f, strict=True)
        header = [next(reader)[0] for _ in range(15)]
        if (f"{end.replace(day=1)} ~ {end}" not in header[7] or "아파트(매매)" not in header[8]
                or not all("전체" in h for h in header[10:15])):
            raise ValueError(f"Unexpected export range {end}")
        fields = next(reader)
        if fields[5] != "단지명" or fields[16] != "해제사유발생일":
            raise ValueError("Unexpected CSV format")
        ym = end.strftime("%Y%m")
        for row in reader:
            if not row:
                continue
            count += 1
            if len(row) != len(fields) or int(row[0]) != count or row[7] != ym:
                raise ValueError(f"Invalid row {ym}/{count}")
            if row[16].strip() not in ("", "-"):
                cancelled += 1
                continue
            price = int(row[9].replace(",", ""))
            if exclude is not None:
                sig = trade_id(row[1], row[2], row[5], row[6], ym, row[8], price, row[11])
                if exclude[sig]:
                    exclude[sig] -= 1
                    continue
            size = exact_area(row[6])
            if not size or price <= 0 or not row[5]:
                raise ValueError(f"Invalid sale {ym}/{count}")
            for k in price_keys(row[1], row[5], size, row[2], row[14]):
                if price > highs.get(k, 0):
                    highs[k] = price
    if not highs:
        raise ValueError(f"No valid sales for {ym}")
    return highs, count, cancelled


def month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def unique_winners(rows):
    winners = {}
    for row in rows:
        if row.get("is_presale"):
            continue
        key = group(row)
        if key not in winners or row["deal_amount"] > winners[key]["deal_amount"]:
            winners[key] = row
    return list(winners.values())


def classify(rows, highs):
    result = [dict(r, is_record=False) for r in rows]
    for r in unique_winners(result):
        prior = max(highs.get(k, 0) for k in keys(r))
        if prior and r["deal_amount"] > prior:
            r["is_record"] = True
    return result

@lru_cache(maxsize=1)
def load_index():
    with gzip.open(INDEX, "rt", encoding="utf8") as f:
        data = json.load(f)
    expected = {f"{year}{month:02}" for year in range(2006, 2027) for month in range(1, 13)
                if (year, month) <= (2026, 7)}
    if data.get("basis") != AREA_BASIS or set(data["months"]) != expected or not all(data["months"].values()) or not data["highs"]:
        raise ValueError("Incomplete nationwide historical baseline")
    return data["highs"]


def next_month(ym):
    year, month = divmod(int(ym), 100)
    return f"{year + (month == 12)}{month % 12 + 1:02}"


def window_highs(snapshot, rows, first_month, batch):
    """Rebuild recent maxima from active sales, freezing only months leaving the API window."""
    if snapshot and snapshot.get("basis") != AREA_BASIS:
        raise ValueError("Incompatible historical area basis")
    closed = snapshot.get("closed", {})
    start = snapshot.get("first", "202608")
    if start != first_month:
        if next_month(start) != first_month or not snapshot.get("oldest"):
            raise ValueError("Gap in national trade history; archived month required")
        closed = closed.copy()
        merge(closed, snapshot["oldest"])
    prior = load_index().copy()
    merge(prior, closed)
    remove = Counter(signature(r) for r in batch if not r.get("is_presale"))
    oldest = {}
    for row in rows:
        if row.get("is_presale"):
            continue
        sig = signature(row)
        is_new = remove[sig] > 0
        if is_new:
            remove[sig] -= 1
        price = row["deal_amount"]
        for key in keys(row):
            if sig[4] == first_month and price > oldest.get(key, 0):
                oldest[key] = price
            if not is_new and price > prior.get(key, 0):
                prior[key] = price
    if any(remove.values()) or not oldest:
        raise ValueError("Incomplete coverage for today's trade comparison")
    return prior, dict(basis=AREA_BASIS, first=first_month, closed=closed, oldest=oldest)
