import unittest
from app.services.payment_rates import tripay_channels


class MerchantRates(unittest.TestCase):
    def test_merchant_only(self):
        row = dict(code="QRIS", active=True, fee_merchant=dict(flat=750, percent="0.750"),
                   fee_customer=dict(flat=999, percent=2))
        self.assertEqual(tripay_channels([row]), [dict(name="Tripay:QRIS", flat=750, bps=75)])
        self.assertEqual(tripay_channels([row, row]), [])
        for change in [dict(active=False), dict(maintenance=True), dict(status="down"),
                       dict(code="<bad>"), dict(fee_merchant=None), dict(fee_merchant=500),
                       dict(fee_merchant=dict(flat=750)), dict(fee_merchant=dict(flat=0, percent="0.751"))]:
            self.assertEqual(tripay_channels([{**row, **change}]), [])

    def test_invalid_responses(self):
        for rows in [None, {}, [None], ["error"], [{"active": True}]]:
            self.assertEqual(tripay_channels(rows), [])
