from datetime import date
from unittest import TestCase
from unittest.mock import patch

import apartment_highs as h
import apt_today_closings_fetch as direct
from realestate_transactions_fetch import build_digest
from transaction_schedule import complete_today


def row(price, **changes):
    return dict(dict(region_name="울산광역시 북구", dong="명촌동", jibun="BL-126-101",
                     building_name="평창리비에르2차", area=84.5532, build_year="2003",
                     year="2026", month="9", day="16", floor="15", deal_amount=price,
                     price_per_pyeong=1779), **changes)


class HistoricalHighTests(TestCase):
    def test_one_strict_winner_with_tie_and_nearby_area(self):
        batch = [row(39600), row(45500), row(45500), row(44000, area=84.98),
                 row(62000, is_presale=True)]
        for ordered in (batch, batch[::-1]):
            result = h.classify(ordered, dict.fromkeys(h.keys(batch[0]), 42300))
            self.assertEqual([r["deal_amount"] for r in result if r["is_record"]], [45500])
            body = build_digest(date(2026, 12, 22), result)
            self.assertIn("전국 4건 (🔥1)", body)
            self.assertIn("울산 4건 (🔥1)", body)
            self.assertEqual(body.split("[눈에 띄는 거래]")[0].count("평창리비에르2차"), 1)
            self.assertTrue(complete_today(body, date(2026, 12, 22)))

    def test_equal_lower_unknown_and_renamed(self):
        previous = dict.fromkeys(h.keys(row(36000)), 36000)
        for sale in [row(36000), row(32100), row(33000, building_name="옛이름"),
                     row(50000, dong="다른동"), row(50000, area=59)]:
            self.assertFalse(h.classify([sale], previous)[0]["is_record"])

    def test_distinct_exclusive_areas_in_same_approximate_size(self):
        a, b = row(45500), row(44000, area=84.5533)
        prior = {next(h.keys(a)): 45000, next(h.keys(b)): 42000}
        self.assertEqual(list(h.keys(a)), list(h.keys(row(45000, area="84.55320"))))
        result = h.classify([a, b, row(43000), row(45500)], prior)
        self.assertEqual([r["area"] for r in result if r["is_record"]], [84.5532, 84.5533])
        text = build_digest(date(2026, 12, 23), result)
        for area in ("84.5532", "84.5533"):
            self.assertEqual(text.count("전용 " + area + "㎡"), 1)
        self.assertIn("전국 4건 (🔥2)", text)
        with self.assertRaises(ValueError):
            h.window_highs({"first": "202608"}, [a], "202608", [])

    def test_production_cannot_publish_supply_only_summary(self):
        import ensure_transactions_daily as recovery
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        fetch = Mock()
        with TemporaryDirectory() as folder:
            self.assertFalse(recovery.recover(date(2026, 12, 23), folder, fetch=fetch, require_exact=True))
            fetch.assert_not_called()

    def test_archive_is_complete(self):
        self.assertGreater(len(h.load_index()), 200000)

    @patch.object(h, "load_index", return_value={})
    def test_window_rolls_once_and_excludes_today(self, _):
        old = row(42300, month="8")
        new = row(45500)
        prior, snapshot = h.window_highs({}, [old, new], "202608", [new])
        self.assertTrue(h.classify([new], prior)[0]["is_record"])
        prior, snapshot = h.window_highs(snapshot, [new], "202609", [new])
        self.assertEqual(prior[next(h.keys(old))], 42300)
        with self.assertRaises(ValueError):
            h.window_highs(snapshot, [new], "202611", [new])
        with self.assertRaises(ValueError):
            h.window_highs(snapshot, [new], "202609", [new, new])

    def test_direct_feed_duplicate_updates_both_counts(self):
        rows = [dict(id=i, danjiName="단지", amount=p, isPYAllTimeHigh=True,
                     type=dict(supplyPY=34), sido=dict(shortName="서울"),
                     sigungu=dict(name="강남구")) for i, p in enumerate((50000, 60000))]
        day, body = direct.build_digest(dict(
            since="2026-12-21T20:00:00Z", totalCount=2, allTimeHighCount=2,
            preconstructedSaleCount=0, allTimeHighTransactions=rows,
            sidoStats=[dict(sidoShortName="서울", count=2, allTimeHighCount=2)]))
        self.assertTrue(complete_today(body, day))
        self.assertIn("서울 2건 (🔥1)", body)
        self.assertIn("6억 신고가", body)
        self.assertNotIn("5억 신고가", body)
