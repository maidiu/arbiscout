from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import comps_api


class CompsAPITests(unittest.TestCase):
    def test_normalizes_sold_items_and_conditions(self):
        payload = {"items": [
            {"item_id": "1", "title": "EA SPORTS College Football 27 PS5 New",
             "last_sold": "2026-11-28T10:00:00Z", "price": 39.99,
             "url": "https://www.ebay.com/itm/1"},
            {"item_id": "2", "title": "EA Sports College Football 27 PS5 Used",
             "last_sold": "2026-11-27T10:00:00Z", "price": 30.0,
             "condition": "used", "url": "https://www.ebay.com/itm/2"},
        ]}
        rows = comps_api.observations_from_payload(payload, "https://api.compsapi.com/v1/sold", "NEW")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["condition"] == "NEW" for row in rows))
        self.assertTrue(all(row["price_status"] == "COMP_API_SOLD" for row in rows))
        self.assertEqual(rows[0]["paid_price"], 39.99)

    def test_condition_mapping(self):
        self.assertEqual(comps_api.normalize_condition("open_box"), "OPEN_BOX")
        self.assertEqual(comps_api.normalize_condition("refurbished"), "REFURBISHED")
        self.assertEqual(comps_api.normalize_condition("pre-owned"), "USED")
        self.assertEqual(comps_api.normalize_condition("", "Used PS5 console"), "USED")


if __name__ == "__main__":
    unittest.main()
