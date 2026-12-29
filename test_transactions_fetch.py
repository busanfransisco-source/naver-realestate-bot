import unittest
from datetime import date
from pathlib import Path
import json
import os
import tempfile
from unittest import mock

from realestate_transactions_fetch import (
    build_digest,
    already_collected_today,
    classify_records,
    complex_area_key,
    format_per_pyeong,
    parse_government_csv,
    tokenized_rows,
    fetch_nationwide_api,
    collect_transaction_rows,
    seen_tokens_for_state,
    api_months,
    STATE_VERSION,
)
from transaction_area_format import approximate_pyeong_type


class TransactionDigestTests(unittest.TestCase):
    def test_summary_blank_lines_match_approved_format(self):
        digest = build_digest(date(2026, 10, 6), [])
        self.assertIn('전국 0건 (🔥0)\n\n분양권/입주권 0건', digest)
        self.assertIn('💎 1억클럽 0건\n\n전날 저장본', digest)
        self.assertNotIn('※ 평형은', digest)
        self.assertNotIn('※ 같은 단지', digest)

    def test_normal_empty_new_records_display_zero_not_pending(self):
        digest = build_digest(date(2026, 10, 6), [])
        self.assertIn('10/6(화) 신규 등록 실거래가', digest)
        self.assertIn('전국 0건', digest)
        self.assertIn('새로 추가된 거래가 없습니다.', digest)
        self.assertNotIn('수집 중', digest)
        self.assertNotIn('집계 대기', digest)

    def sample(self, **changes):
        row = {
            "region_code": "11140",
            "region_name": "서울특별시 중구",
            "year": "2026",
            "month": "9",
            "day": "13",
            "dong": "순화동",
            "jibun": "1",
            "building_name": "덕수궁롯데캐슬",
            "area": 92.0,
            "floor": "12",
            "deal_amount": 150000,
            "price_per_pyeong": 5400,
        }
        row.update(changes)
        return row

    def test_duplicate_transactions_keep_their_count(self):
        rows = [self.sample(), self.sample()]
        self.assertEqual(len(tokenized_rows(rows)), 2)

    def test_api_months_can_cover_late_reported_contracts(self):
        self.assertEqual(
            api_months(date(2026, 9, 14), 5),
            ["202605", "202606", "202607", "202608", "202609"],
        )

    def test_record_high_requires_prior_history(self):
        row = self.sample()
        no_history = classify_records([row], {})[0]
        self.assertFalse(no_history["is_record"])
        key = complex_area_key(row)
        with_history = classify_records([row], {key: 140000})[0]
        self.assertTrue(with_history["is_record"])

    def test_digest_has_requested_spacing_and_no_source_link(self):
        row = self.sample(is_record=True)
        text = build_digest(date(2026, 9, 13), [row])
        self.assertTrue(text.startswith("9/13(일) 신규 등록 실거래가\n\n"))
        self.assertIn("전국 1건 (🔥1)", text)
        self.assertIn("\n\n[지역별 실거래가]\n", text)
        self.assertIn("서울 1건 (🔥1)", text)
        self.assertIn("\n\n[주요 신고가]\n", text)
        self.assertNotIn("수집 이후", text)
        self.assertNotIn("http", text)
        self.assertNotIn("오늘의 아파트", text)

    def test_all_regions_are_listed_and_fire_marker_is_fixed(self):
        rows = [
            self.sample(region_name=f"지역{i} 시군구", is_record=(i == 0), building_name=f"단지{i}")
            for i in range(6)
        ]
        text = build_digest(date(2026, 9, 13), rows)
        self.assertEqual(text.count("건 (🔥"), 7)
        for i in range(6):
            self.assertIn(f"지역{i} 1건 (🔥{1 if i == 0 else 0})", text)

    def test_regions_are_sorted_by_population_not_transaction_count(self):
        rows = [
            self.sample(region_name="세종특별자치시 세종시", building_name=f"세종{i}")
            for i in range(5)
        ]
        rows.extend(
            [
                self.sample(region_name="서울특별시 중구", building_name="서울"),
                self.sample(region_name="경기도 수원시 장안구", building_name="경기"),
                self.sample(region_name="인천광역시 연수구", building_name="인천"),
                self.sample(region_name="부산광역시 남구", building_name="부산"),
            ]
        )
        text = build_digest(date(2026, 9, 13), rows)
        self.assertLess(text.index("서울 1건"), text.index("경기 1건"))
        self.assertLess(text.index("경기 1건"), text.index("인천 1건"))
        self.assertLess(text.index("인천 1건"), text.index("부산 1건"))
        self.assertLess(text.index("부산 1건"), text.index("세종 5건"))

    def test_one_eok_club_uses_per_pyeong_value(self):
        regular = self.sample(
            building_name="평당일억단지",

            price_per_pyeong=10000,
            deal_amount=300000,
            is_record=False,
        )
        record = self.sample(
            building_name="평당일억신고가",
            price_per_pyeong=11000,
            deal_amount=330000,
            is_record=True,
        )
        text = build_digest(date(2026, 9, 13), [regular, record])
        self.assertIn("전국 2건 (🔥1)", text)
        self.assertIn("🚀 1억클럽 신고가 1건", text)
        self.assertIn("💎 1억클럽 1건", text)
        self.assertIn("\n\n[1억 클럽]\n", text)
        self.assertIn("평당일억신고가", text)
        self.assertIn("신고가🚀 1.1억/전용평", text)
        self.assertEqual(format_per_pyeong(10000), "1억/전용평")
        self.assertNotIn("\n\n[주요 신고가]\n", text)

    def test_requested_pyeong_type_applies_to_all_sizes_without_changing_club_basis(self):
        self.assertEqual(approximate_pyeong_type(59), 26)
        self.assertEqual(approximate_pyeong_type(59.97), 26)
        self.assertEqual(approximate_pyeong_type(84), 34)
        self.assertEqual(approximate_pyeong_type(84.99), 34)
        self.assertEqual(approximate_pyeong_type(49), 22)
        self.assertEqual(approximate_pyeong_type(114), 44)
        rows = [
            self.sample(area=59.97, building_name="59형", deal_amount=280000,
                        price_per_pyeong=15435, is_record=True),
            self.sample(area=84.99, building_name="84형", deal_amount=170000,
                        price_per_pyeong=6612, is_record=True),
        ]
        text = build_digest(date(2026, 9, 30), rows)
        self.assertIn("59형 약26평형(전용 59.97㎡) 28억 신고가🚀 1.54억/전용평", text)
        self.assertIn("84형 약34평형(전용 84.99㎡) 17억 신고가 6.6천/전용평", text)
        self.assertIn("🚀 1억클럽 신고가 1건", text)

    def test_every_nationwide_record_high_is_listed(self):
        rows = [
            self.sample(
                building_name=f"신고가단지{i}",
                deal_amount=100000 + i,
                is_record=True,
            )
            for i in range(8)
        ]
        text = build_digest(date(2026, 9, 13), rows)
        for i in range(8):
            self.assertIn(f"신고가단지{i}", text)

    def test_record_highs_are_grouped_by_region_then_price_descending(self):
        rows = [
            self.sample(region_name="부산광역시 남구", building_name="부산50억", deal_amount=500000, is_record=True),
            self.sample(region_name="서울특별시 중구", building_name="서울10억", deal_amount=100000, is_record=True),
            self.sample(region_name="인천광역시 연수구", building_name="인천25억", deal_amount=250000, is_record=True),
            self.sample(region_name="경기도 수원시 장안구", building_name="경기30억", deal_amount=300000, is_record=True),
            self.sample(region_name="서울특별시 강남구", building_name="서울20억", deal_amount=200000, is_record=True),
        ]
        text = build_digest(date(2026, 9, 13), rows)
        names = ["서울20억", "서울10억", "경기30억", "인천25억", "부산50억"]
        positions = [text.index(name) for name in names]
        self.assertEqual(positions, sorted(positions))
        headings = ["🏙️ 서울", "🏘️ 경기", "🌉 인천", "🌊 부산"]
        heading_positions = [text.index(heading) for heading in headings]
        self.assertEqual(heading_positions, sorted(heading_positions))
        self.assertLess(text.index("🏙️ 서울"), text.index("서울20억"))
        self.assertLess(text.index("🌊 부산"), text.index("부산50억"))

    def test_government_csv_excludes_cancelled_deals(self):
        source = "\n".join(
            [
                '"안내"',
                '"NO","시군구","번지","본번","부번","단지명","전용면적(㎡)","계약년월","계약일","거래금액(만원)","동","층","매수자","매도자","건축년도","도로명","해제사유발생일","거래유형","중개사소재지","등기일자"',
                '"1","서울특별시 중구 순화동","1","1","0","덕수궁롯데캐슬","92","202609","13","150,000","-","12","개인","개인","2016","길","-","중개거래","서울 중구","-"',
                '"2","서울특별시 중구 순화동","1","1","0","취소단지","84","202609","13","100,000","-","3","개인","개인","2010","길","20260913","중개거래","서울 중구","-"',
            ]
        )
        rows = parse_government_csv(source.encode("cp949"))
        self.assertEqual([row["building_name"] for row in rows], ["덕수궁롯데캐슬"])

    def test_presale_csv_rows_are_marked_separately(self):
        source = "\n".join(
            [
                '"안내"',
                '"NO","시군구","번지","단지명","전용면적(㎡)","거래금액(만원)","층","매수","매도","계약년월","계약일","분/입주권","해제사유발생일","거래유형","중개사소재지"',
                '"1","경기도 평택시 가재동","가-","분양단지","84.9","44,580","18","개인","개인","202609","14","분양권","-","중개거래","경기 평택시"',
            ]
        )
        rows = parse_government_csv(
            source.encode("cp949"), property_type="분양권/입주권"
        )
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["is_presale"])
        self.assertEqual(rows[0]["property_type"], "분양권/입주권")

    def test_same_day_success_skips_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.getcwd()
            os.chdir(tmp)
            try:
                target = date(2026, 9, 14)
                Path("transactions-state.json").write_text(
                    json.dumps(
                        {"version": STATE_VERSION, "last_output_date": "2026-09-14"}
                    ),
                    encoding="utf-8",
                )
                Path("transactions.txt").write_text(
                    "9/14(월) 신규 등록 실거래가\n\n전국 0건 (🔥0)\n분양권/입주권 0건\n[지역별 실거래가]\n",
                    encoding="utf-8",
                )
                self.assertTrue(already_collected_today(target))
            finally:
                os.chdir(previous)

    def test_api_preflight_failure_stops_before_bulk_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            codes = Path(tmp) / "codes.json"
            codes.write_text(
                json.dumps({"11110": "서울특별시 종로구", "11140": "서울특별시 중구"}),
                encoding="utf-8",
            )
            with mock.patch("realestate_transactions_fetch.REGION_CODES_PATH", codes), \
                 mock.patch(
                     "realestate_transactions_fetch.fetch_api_region_month",
                     side_effect=RuntimeError("API unavailable"),
                 ) as fetch:
                with self.assertRaisesRegex(RuntimeError, "API unavailable"):
                    fetch_nationwide_api(date(2026, 9, 14), "key")
                fetch.assert_called_once()

    def test_presale_timeout_does_not_discard_apartment_rows(self):
        apartment = self.sample(building_name="오늘신고가")
        with mock.patch(
            "realestate_transactions_fetch.fetch_nationwide_api",
            return_value=[apartment],
        ), mock.patch(
            "transaction_presale.fetch_rows",
            side_effect=TimeoutError("CSV timeout"),
        ):
            rows, source, complete, status = collect_transaction_rows(
                date(2026, 9, 18), "service-key"
            )
        self.assertEqual(rows, [apartment])
        self.assertFalse(complete)
        self.assertEqual(status, 'timeout')
        self.assertIn("분양권 CSV 일시 실패", source)

    def test_partial_collection_preserves_previous_seen_tokens(self):
        self.assertEqual(
            seen_tokens_for_state({"new-apartment"}, {"old-presale"}, False),
            ["new-apartment", "old-presale"],
        )
        self.assertEqual(
            seen_tokens_for_state({"new-apartment"}, {"old-presale"}, True),
            ["new-apartment"],
        )


if __name__ == "__main__":
    unittest.main()
