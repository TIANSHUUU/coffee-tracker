import unittest
from unittest import mock

import update_coffee_list as u
from field_extraction import extract_structured, flavour_items_from_prose


def row(label, value):
    return (f'<div class="product-details-row"><span class="product-details-label">{label}</span>'
            f'<span class="product-details-value">{value}</span></div>')


# Real Dukes markup (trimmed): summary rows + a <dl> of technical details.
DUKES = ('<html><body>' + row("Roast Style", '<a href="/x">Filter</a>')
         + row("Origin", "Harowelabu, Guji, Ethiopia")
         + row("Notes", "Smooth and tea-like with bright malic acidity and delicate florals. Layers of "
                        "wild strawberry, yellow peach and sweet plum, finishing with a subtle hint of hibiscus.")
         + row("Process", "96-hour Anaerobic Natural")
         + '<dl><div class="dukes-pdp-detail-row"><dt>Producer</dt><dd>Desta Ware Dole</dd></div>'
           '<div class="dukes-pdp-detail-row"><dt>Variety</dt><dd> 74110 </dd></div>'
           '<div class="dukes-pdp-detail-row"><dt>Region</dt><dd>Harowelabu, Guji</dd></div></dl></body></html>')

MECCA = ('<p class="product--text"><p><strong>Vibrant & Fruity</strong><strong><br/></strong>Honeydew & Green Grape</p></p>'
         '<p><strong>Country/Region:</strong> <span>Chalatenango, El Salvador</span></p>'
         '<p><strong>Elevation:</strong> 1650 masl</p><p><strong>Coffee Varietal:</strong> Pacamara</p>'
         '<p><strong>Coffee Process:</strong> Natural</p>')


class FakeResponse:
    def __init__(self, status, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}


class FakeSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), 0

    def get(self, url, timeout=None):
        self.calls += 1
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


class TestProductPageSpecs(unittest.TestCase):
    def setUp(self):
        u._page_waits = 0
        patcher = mock.patch.object(u.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def specs(self, *responses):
        self.session = FakeSession(*responses)
        return u.fetch_product_page_specs(self.session, "https://shop.example/products/x")

    def test_dukes_label_value_rows(self):
        out = extract_structured([], self.specs(FakeResponse(200, DUKES)))
        self.assertEqual(out["origin"], "Harowelabu, Guji, Ethiopia")
        self.assertEqual(out["process"], "Anaerobic, Natural")
        self.assertEqual(out["varietal"], "74110")
        self.assertEqual(out["flavour"],
                         "tea-like, delicate florals, wild strawberry, yellow peach, sweet plum, hibiscus")

    def test_mecca_markup_still_works(self):
        out = extract_structured([], self.specs(FakeResponse(200, MECCA)))
        self.assertEqual(out, {"origin": "Chalatenango, El Salvador", "process": "Natural",
                               "varietal": "Pacamara", "flavour": "Honeydew & Green Grape"})

    def test_429_waits_for_retry_after_then_succeeds(self):
        specs = self.specs(FakeResponse(429, headers={"Retry-After": "60"}), FakeResponse(200, DUKES))
        self.assertIn("Harowelabu", specs)
        self.assertIn(mock.call(60), self.sleep.call_args_list)

    def test_429_forever_is_bounded_per_run(self):
        self.assertEqual(self.specs(FakeResponse(429, headers={"Retry-After": "60"})), "")
        first = self.session.calls
        self.assertLessEqual(first, 4)
        # Throttling is IP-wide: another store must not wait all over again.
        u.fetch_product_page_specs(self.session, "https://other.example/products/y")
        self.assertEqual(self.session.calls, first + 1)


class TestPreviousSpecsFallback(unittest.TestCase):
    URL = "https://shop.example/products/x"
    PREV = {"product_url": URL, "status": "ok", "origin": "Guji, Ethiopia", "process": "Washed",
            "varietal": "74110", "flavour_profile": "peach, jasmine", "price_aud": "1.00"}

    def scrape(self, page):
        product = {"title": "Ethiopia X", "handle": "x", "product_type": "Coffee", "body_html": "",
                   "tags": ["category-filter-roast"],
                   "variants": [{"title": "250g / Whole Bean", "price": "29.00", "available": True}]}

        class Shop:
            def get(self, url, timeout=None):
                if "/collections/" in url:
                    r = FakeResponse(200)
                    r.json = lambda: {"products": [product]}
                    return r
                return FakeResponse(404) if ".json" in url else page

        with mock.patch.object(u.time, "sleep"), \
                mock.patch.object(u, "_page_waits", u.MAX_PAGE_WAITS), \
                mock.patch.object(u, "_previous_specs", {self.URL: self.PREV}):
            items, _ = u.scrape_shopify_collection_json(
                Shop(), "X", "https://shop.example/collections/coffee",
                grind_variants=True, product_page_specs=True)
        return items[0]

    def test_throttled_page_keeps_last_known_specs_but_live_price(self):
        i = self.scrape(FakeResponse(429))
        self.assertEqual((i.origin, i.process, i.varietal, i.flavour_profile),
                         ("Guji, Ethiopia", "Washed", "74110", "peach, jasmine"))
        self.assertEqual((i.price_aud, i.roast_profile), ("29.00", "filter"))

    def test_live_page_wins(self):
        self.assertEqual(self.scrape(FakeResponse(200, DUKES)).origin, "Harowelabu, Guji, Ethiopia")


class TestFlavourItemsFromProse(unittest.TestCase):
    CASES = {
        "Raspberry, Muscat grape and white peach. An elegant and floral coffee with honey sweetness and a delicate jasmine tea finish.":
            "Raspberry, Muscat grape, white peach, floral, honey sweetness, delicate jasmine tea",
        "Balanced, full bodied and complex. Vibrant, red apple, caramel, milk chocolate and cherry.":
            "red apple, caramel, milk chocolate, cherry",
        "Sweet peach and bright citrus, with delicate jasmine florals and a honeysuckle finish.":
            "Sweet peach, bright citrus, delicate jasmine florals, honeysuckle",
        "Fruit-forward, with notes of purple grape and blackberry, and a lingering jammy finish.":
            "purple grape, blackberry",
        "Sweet and vibrant, with blackcurrant, dried fig and a bright lime finish.":
            "blackcurrant, dried fig, bright lime",
        "Rose florals lead to pomegranate and dried apricot, with a hint of strawberry. Subtle jasmine tea notes emerge as the coffee cools.":
            "Rose florals, pomegranate, dried apricot, strawberry, jasmine tea",
        "Rich and bold with notes of cocoa, sweet plum and nougat.": "cocoa, sweet plum, nougat",
        "Smooth, clean and well balanced.": "",
    }

    def test_real_notes(self):
        for text, want in self.CASES.items():
            with self.subTest(text=text):
                self.assertEqual(flavour_items_from_prose(text), want)


class TestExclusions(unittest.TestCase):
    def test_non_beans(self):
        for t in ["Ethiopia Bedaye — Organic Coffee Steep Bags", "Clockwork Fresh Chai Blend",
                  "Mass Organic Drinking Chocolate", "Honduras La Ardilla (Decaffeinated)"]:
            self.assertTrue(u.should_exclude_product(t), t)
        for t in ["Dukes Blend", "Colombia Raquel Lasso — Gesha", "Thailand Chiang Rai"]:
            self.assertFalse(u.should_exclude_product(t), t)


if __name__ == "__main__":
    unittest.main()
