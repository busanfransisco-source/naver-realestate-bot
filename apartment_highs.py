"""Apartment trade maxima by complex and displayed approximate size, in 만원."""
import calendar
import csv
import gzip
import hashlib
import json
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

from transaction_area_format import approximate_pyeong_type

INDEX = Path(__file__).with_name("apartment-highs-200601-202607.json.gz")


def group(row):
    return ("".join((row["region_name"] + row["dong"]).split()),
            "".join(row["building_name"].split()), approximate_pyeong_type(row["area"]))


def price_keys(address, name, size, lot, built):
    # Also check the parcel and construction year to catch renamed complexes.
    prefix = "".join(address.split()) + "|" + str(size) + "|"
    yield hashlib.sha256((prefix + "n:" + "".join(name.split())).encode()).hexdigest()[:24]
    if lot not in ("", "-", "0") and built and built.isdigit():
        yield hashlib.sha256((prefix + "l:" + lot + "|" + built).encode()).hexdigest()[:24]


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
            size = approximate_pyeong_type(row[6])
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
