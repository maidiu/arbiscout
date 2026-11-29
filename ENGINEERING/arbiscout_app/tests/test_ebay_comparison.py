import json
from datetime import datetime,timezone
from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import ebay_comparison as e

DELL={'key':'dell:dc16255','title':'Dell 16 Laptop','model':'DC16255','ebay_query':'Dell DC16255',
      'url':'https://www.dell.com/en-us/shop/laptop-computers/spd/dell16laptopdc16255/dc16255_fixed_10',
      'current_price':649.99,'regular_price':1099.99,'discount_percent':40.9,'savings':450.0,
      'price_conflict':False,'variant_conflict':False}

RETAIL={'key':'bestbuy:123','title':'Sony WH-1000XM5 Wireless Noise Canceling Headphones - Black',
        'url':'https://www.bestbuy.com/product/x/123','current_price':199.99,'regular_price':399.99,
        'discount_percent':50.0,'savings':200.0,'price_conflict':False,'variant_conflict':False}

def sold_card(id,title,dt,price,extra='',condition='Brand New'):
    condition_html=f'<span class="s-item__subtitle">{condition}</span>' if condition else ''
    return f'<li class="s-item"><a class="s-item__link" href="https://www.ebay.com/itm/{id}"><h3 class="s-item__title">{title}</h3></a><span class="s-item__price">${price}</span><span class="s-item__ended-date">Sold {dt}</span>{condition_html}<span>{extra}</span></li>'

class EBayEvidenceTests(unittest.TestCase):
    def test_filters_dates_price_and_best_offer(self):
        page=''.join([sold_card('111111111111',RETAIL['title'],'Nov 06, 2026','310.00'),
                      sold_card('222222222222',RETAIL['title'],'Nov 03, 2026','315.00'),
                      sold_card('333333333333',RETAIL['title'],'Oct 31, 2026','320.00'),
                      sold_card('444444444444',RETAIL['title'],'Oct 01, 2026','999.00'),
                      sold_card('555555555555',RETAIL['title'],'Nov 02, 2026','450.00','Best offer accepted'),
                      sold_card('666666666666','Sony WH-1000XM4 headphones','Nov 01, 2026','100.00')])
        obs,status=e.parse_ebay_sold_html(page,e.search_url('Sony'))
        self.assertEqual((len(obs),status),(6,'PARSED'))
        r=e.qualify(RETAIL,obs,datetime(2026,11,7,tzinfo=timezone.utc))
        self.assertEqual(r['historical_median'],315.0)
        self.assertEqual(r['sample_count'],3)
        self.assertAlmostEqual(r['gap'],115.01)
        self.assertEqual(r['diagnostics']['unknown_best_offer'],1)
    def test_sold_range_and_typical_band(self):
        prices=['300.00','310.00','320.00','330.00']
        page=''.join(sold_card(str(100000000000+i),RETAIL['title'],'Nov 06, 2026',p)
                     for i,p in enumerate(prices))
        obs,_=e.parse_ebay_sold_html(page,e.search_url('Sony'))
        r=e.qualify(RETAIL,obs,datetime(2026,11,7,tzinfo=timezone.utc))
        self.assertEqual((r['sold_low'],r['sold_high'],r['sold_mean'],r['historical_median']),
                         (300.0,330.0,315.0,315.0))
        self.assertEqual((r['typical_low'],r['typical_high']),(307.5,322.5))
        self.assertTrue(r['retail_below_low'])
        self.assertTrue(r['retail_below_median'])
    def test_no_dates_is_not_thirty_day_evidence(self):
        obs,status=e.parse_ebay_sold_html(sold_card('111111111111',RETAIL['title'],'','350.00'),'https://www.ebay.com/sch/i.html')
        self.assertEqual(e.qualify(RETAIL,obs,datetime(2026,11,7,tzinfo=timezone.utc))['status'],'INSUFFICIENT_VERIFIED_SALES')
    def test_no_model_token_is_hold(self):
        bad={**RETAIL,'title':'Generic Headphones with No Model'}
        self.assertFalse(e.model_match(bad,RETAIL['title'])[0])
    def test_only_retail_complete_top20(self):
        goods=[{**RETAIL,'current_price':None,'discount_percent':99},RETAIL]
        self.assertEqual(len(e.choose_deals(goods)),1)
    def test_llm_identity_can_rescue_regex_miss(self):
        obs = [{"item_id": "x", "title": "Dell 16 Laptop 16GB 512GB",
                "sold_at": "2026-11-10T00:00:00+00:00", "displayed_price": 600.0,
                "paid_price": 600.0, "price_status": "DISPLAYED_SOLD",
                "condition": "NEW"}]
        as_of = datetime(2026, 11, 17, tzinfo=timezone.utc)
        self.assertEqual(e.qualify(DELL, obs, as_of)["sample_count"], 0)
        rescued = e.qualify(DELL, obs, as_of, identity_verified=True)
        self.assertEqual(rescued["sample_count"], 1)
        self.assertEqual(rescued["historical_median"], 600.0)

    def test_no_model_brand_and_keyword_matches_ea_and_rejects_wrong_brand(self):
        ea = {"key": "bestbuy:ea27", "title": "EA SPORTS College Football 27 - PlayStation 5",
              "model": None, "ebay_query": "EA SPORTS College Football 27 - PlayStation 5",
              "url": "https://www.bestbuy.com/product/ea-sports-college-football-27/1",
              "current_price": 39.99, "regular_price": 69.99,
              "discount_percent": 42.9, "savings": 30.0,
              "price_conflict": False, "variant_conflict": False}
        with tempfile.TemporaryDirectory() as temp:
            fixtures = Path(temp)
            (fixtures / "ea.html").write_text(
                '<input id="gh-ac" value="EA SPORTS College Football 27 - PlayStation 5">'
                + ''.join(sold_card(str(800000000000+i), "EA SPORTS College Football 27 - PlayStation 5",
                                    'Nov 10, 2026', '35.00') for i in range(3)))
            (fixtures / "insignia.html").write_text(
                '<input id="gh-ac" value="Insignia - 50 Class F50 Series LED 4K UHD Smart Fire TV">'
                + ''.join(sold_card(str(810000000000+i), "Insignia - 50 Class F50 Series LED 4K UHD Smart Fire TV",
                                    'Nov 10, 2026', '200.00') for i in range(3)))
            mapping, unmatched, scores = e.map_fixtures(fixtures, [ea])
            self.assertEqual(mapping[0].name, "ea.html")
            self.assertIn("insignia.html", unmatched)
            observations, _ = e.parse_ebay_sold_html(
                (fixtures / "ea.html").read_text(), e.search_url(ea["ebay_query"]))
            result = e.qualify(ea, observations, datetime(2026, 11, 17, tzinfo=timezone.utc))
            self.assertEqual(result["sample_count"], 3)
            self.assertEqual(result["status"], "PROVISIONAL_SOLD_DISPLAY_COMPARISON")

    def test_condition_filter_rejects_pre_owned_open_box_and_unknown(self):
        page = ''.join([
            sold_card('700000000001', RETAIL['title'], 'Nov 10, 2026', '300.00', condition='Brand New'),
            sold_card('700000000002', RETAIL['title'], 'Nov 10, 2026', '250.00', condition='Pre-Owned'),
            sold_card('700000000003', RETAIL['title'], 'Nov 10, 2026', '260.00', condition='Open Box'),
            sold_card('700000000004', RETAIL['title'], 'Nov 10, 2026', '240.00', condition=''),
            sold_card('700000000005', 'Remote Control for Sony WH-1000XM5', 'Nov 10, 2026', '19.99'),
        ])
        obs, _ = e.parse_ebay_sold_html(page, e.search_url('Sony'))
        result = e.qualify(RETAIL, obs, datetime(2026, 11, 17, tzinfo=timezone.utc))
        self.assertEqual(result['sample_count'], 1)
        self.assertEqual(result['general_sample_count'], 4)
        self.assertIsNotNone(result['general_historical_median'])
        self.assertEqual(result['diagnostics']['condition_rejected'], 3)
        self.assertEqual(result['diagnostics']['model_rejected'], 1)

    def test_changed_query_still_matches_by_sold_model(self):
        with tempfile.TemporaryDirectory() as temp:
            fixtures=Path(temp)
            page=('<input id="gh-ac" value="Dell 16 inch laptop 16GB">'
                  + ''.join(sold_card(str(200000000000+i),'Dell 16 DC16255 16" Touch Laptop 16GB 512GB',
                                      'Nov 06, 2026','599.99') for i in range(3)))
            (fixtures/'changed-query.html').write_text(page)
            mapping,unmatched,scores=e.map_fixtures(fixtures,[DELL])
            self.assertIn(0,mapping)
            self.assertEqual(unmatched,[])
            self.assertEqual(scores[0]['sold_model_score'],1.0)

    def test_changed_query_does_not_match_wrong_sold_model(self):
        with tempfile.TemporaryDirectory() as temp:
            fixtures=Path(temp)
            page=('<input id="gh-ac" value="Dell DC16255">'
                  + sold_card('300000000001','Acer Aspire 5 15.6" Laptop','Nov 06, 2026','599.99'))
            (fixtures/'wrong-model.html').write_text(page)
            mapping,unmatched,scores=e.map_fixtures(fixtures,[DELL])
            self.assertNotIn(0,mapping)
            self.assertEqual(unmatched,['wrong-model.html'])
            self.assertLess(scores[0]['best_score'],0.7)

    def test_no_model_key_word_and_manual_html_override(self):
        bob = {"key": "bestbuy:bob", "title": "bObsweep - Maxim All-in-One Robot Vacuum & Mop, 22000 Pa Suction, Odor-Filter AutoWash/Dry/Empty Dock, w EdgeReach - Titanium Black",
               "model": None, "ebay_query": "bObsweep - Maxim All-in-One Robot Vacuum Mop",
               "url": "https://www.bestbuy.com/product/bobsweep-maxim/1",
               "current_price": 319.99, "regular_price": 1419.99,
               "discount_percent": 77.5, "savings": 1100.0,
               "price_conflict": False, "variant_conflict": False}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixtures = root / "fixtures"
            fixtures.mkdir()
            (fixtures / "bio.html").write_text(
                '<input id="gh-ac" value="bObsweep - Bio Self-Empty">'
                + ''.join(sold_card(str(400000000000+i), 'bObsweep Bio Self-Empty Robot Vacuum', 'Nov 10, 2026', '200.00')
                          for i in range(3)))
            (fixtures / "maxim.html").write_text(
                '<input id="gh-ac" value="bObsweep - Maxim Robot Vacuum">'
                + ''.join(sold_card(str(500000000000+i), 'bObsweep Maxim Robotic Vacuum & Mop', 'Nov 10, 2026', '220.00')
                          for i in range(3)))
            mapping, unmatched, scores = e.map_fixtures(fixtures, [bob])
            self.assertIn(0, mapping)
            self.assertEqual(mapping[0].name, "maxim.html")
            self.assertIn("bio.html", unmatched)
            manual = root / "manual.html"
            manual.write_text(
                '<input id="gh-ac" value="my custom search">'
                + ''.join(sold_card(str(600000000000+i), 'bObsweep Maxim Robot Vacuum Mop', 'Nov 10, 2026', '225.00')
                          for i in range(3)))
            rows = e.compare_top20(root / "unused.json", root / "out", top=1,
                                   fixture_dir=fixtures, auto_match=True,
                                   deals_override=[bob],
                                   manual_matches={bob["key"]: str(manual)},
                                   as_of=datetime(2026, 11, 17, tzinfo=timezone.utc))
            self.assertEqual(rows[0]["fixture_file"], "manual.html")
            self.assertEqual(rows[0]["comparison"]["sample_count"], 3)

    def test_end_to_end_fixture_ranking(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp);(p/'retail.json').write_text(json.dumps([RETAIL]));(p/'fixtures').mkdir()
            (p/'fixtures'/'01.html').write_text(''.join(sold_card(str(100000000000+i),RETAIL['title'],'Nov 06, 2026','300.00') for i in range(3)))
            rows=e.compare_top20(p/'retail.json',p/'out',top=1,fixture_dir=p/'fixtures',as_of=datetime(2026,11,7,tzinfo=timezone.utc))
            self.assertEqual(rows[0]['comparison']['sample_count'],3)
            self.assertTrue((p/'out'/'index.html').exists())
            self.assertEqual(rows[0]['comparison']['gap'],100.01)
            self.assertIn('eBay sold',(p/'out'/'index.html').read_text())
    def test_no_fixture_produces_unranked_not_faked(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp);(p/'retail.json').write_text(json.dumps([RETAIL]));(p/'empty').mkdir()
            rows=e.compare_top20(p/'retail.json',p/'out',fixture_dir=p/'empty')
            self.assertIsNone(rows[0]['comparison']['gap'])
            self.assertEqual(rows[0]['ebay_status'],'NO_FIXTURE_FOR_PRODUCT')
if __name__=='__main__':unittest.main()
