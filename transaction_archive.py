"""Read-only monthly archive preparation for the nationwide collection workflow."""
import argparse
import gzip
import json
import re
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

from apartment_highs import month_end, monthly
from realestate_transactions_fetch import DOWNLOAD_PAGE, DOWNLOAD_URL, download_form


def collect(months, output):
    if not months or len(months) > 48 or len(set(months)) != len(months):
        raise ValueError("Expected up to 48 distinct calendar months")
    ends = []
    for ym in months:
        if not re.fullmatch(r"20[0-9]{4}", ym) or ym < "200601":
            raise ValueError("Expected YYYYMM")
        end = month_end(int(ym[:4]), int(ym[4:]))
        if end >= date.today():
            raise ValueError("Only closed months")
        ends.append(end)
    output.mkdir(exist_ok=True)
    with requests.Session() as client, TemporaryDirectory() as tmp:
        client.get(DOWNLOAD_PAGE, timeout=30).raise_for_status()
        path = Path(tmp) / "sales.csv"
        for end in ends:
            form = dict(download_form(end), srhFromDt=str(end.replace(day=1)))
            response = client.post(DOWNLOAD_URL, data=form, headers={"Referer": DOWNLOAD_PAGE}, timeout=100)
            response.raise_for_status()
            path.write_bytes(response.content)
            highs, count, cancelled = monthly(path, end)
            with gzip.open(output / f"{end:%Y%m}.json.gz", "xt", encoding="utf8") as f:
                json.dump([count, cancelled, highs], f, separators=(",", ":"))
            print(end, count, cancelled, len(highs), flush=True)
            time.sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("months")
    collect(parser.parse_args().months.split(","), Path("verified-months"))
