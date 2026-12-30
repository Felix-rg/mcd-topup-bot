import unittest
from app.services.payment_rates import tripay_channels


class MerchantRates(unittest.TestCase):
    def test_merchant_only(self):
        row = dict(code="QRIS", active=True, fee_merchant=dict(flat=750, percent="0.750"),
                   fee_customer=dict(flat=999, percent=2))
        self.assertEqual(tripay_channels([row]), [dict(name="Tripay:QRIS", flat=750, bps=75, customer=dict(flat=999, bps=200))])
        self.assertEqual(tripay_channels([row, row]), [])
        for change in [dict(active=False), dict(maintenance=True), dict(status="down"),
                       dict(code="<bad>"), dict(fee_merchant=None), dict(fee_merchant=500),
                       dict(fee_merchant=dict(flat=750)), dict(fee_merchant=dict(flat=0, percent="0.751"))]:
            self.assertEqual(tripay_channels([{**row, **change}]), [])

    def test_customer_pays_and_unknown_fees(self):
        row = dict(code="BRIVA", active=True, fee_merchant=dict(flat=0, percent="0.00"),
                   fee_customer=dict(flat=4250, percent=0))
        self.assertEqual(tripay_channels([row]), [dict(name="Tripay:BRIVA", flat=0, bps=0,
                                                       customer=dict(flat=4250, bps=0))])
        self.assertIsNone(tripay_channels([{**row, "fee_customer": {}}])[0]["customer"])
        missing = {**row, "fee_merchant": {}}
        self.assertEqual(tripay_channels([missing]), [])
        self.assertEqual(tripay_channels([missing, row]), [])

    def test_invalid_responses(self):
        for rows in [None, {}, [None], ["error"], [{"active": True}]]:
            self.assertEqual(tripay_channels(rows), [])
