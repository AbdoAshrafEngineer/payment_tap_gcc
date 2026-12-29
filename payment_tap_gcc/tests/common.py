# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

from unittest.mock import patch

from odoo.addons.payment.tests.common import PaymentCommon


class TapCommon(PaymentCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        cls.secret_key = "sk_test_dummy"
        cls.tap = cls._prepare_provider("tap", update_values={"tap_secret_key": cls.secret_key})
        cls.provider = cls.tap
        cls.currency_kwd = cls._enable_currency("KWD")
        cls.currency_sar = cls._enable_currency("SAR")
        cls.currency = cls.currency_kwd
        cls.amount = 11.125
        cls.reference = "S00042"
        cls.payment_method = cls.env.ref("payment_tap_gcc.payment_method_knet")
        cls.payment_method_id = cls.payment_method.id
        cls.payment_method_code = cls.payment_method.code

        cls.charge_id = "chg_TS01"
        cls.refund_id = "re_TS01"
        cls.charge_data = {
            "id": cls.charge_id,
            "object": "charge",
            "live_mode": False,
            "status": "CAPTURED",
            "amount": 11.125,
            "currency": "KWD",
            "reference": {
                "transaction": cls.reference,
                "order": cls.reference,
                "payment": "3024241314271234567",
                "gateway": "123456789012345",
            },
            "transaction": {
                "created": "1735500000000",
                "url": "https://checkout.example.com/pay?token=abc%2B1&view=&chg=1",
            },
            "response": {"code": "000", "message": "Captured"},
            "source": {"id": "src_kw.knet", "payment_method": "KNET"},
        }
        cls.refund_data = {
            "id": cls.refund_id,
            "object": "refund",
            "status": "REFUNDED",
            "amount": 11.125,
            "currency": "KWD",
            "charge_id": cls.charge_id,
            "reference": {
                "merchant": f"R-{cls.reference}",
                "payment": "3024241314271234568",
                "gateway": None,
            },
            "transaction": {"created": "1735500100000"},
            "response": {"code": "000", "message": "Refunded"},
        }

    def _patch_api(self, return_value=None, side_effect=None):
        """Patch the requests sent to Tap."""
        return patch(
            "odoo.addons.payment.models.payment_provider.PaymentProvider._send_api_request",
            return_value=return_value,
            side_effect=side_effect,
        )

    def _create_charged_tx(self, **values):
        """Create a transaction that is linked to a charge."""
        tx = self._create_transaction("redirect", **values)
        return self._update_transaction(tx, provider_reference=self.charge_id)

    def _create_done_tx(self, **values):
        tx = self._create_charged_tx(**values)
        return self._update_transaction(tx, state="done")
