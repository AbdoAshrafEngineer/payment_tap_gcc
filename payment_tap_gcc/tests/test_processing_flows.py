# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

import json

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_tap_gcc.controllers.main import TapController
from odoo.addons.payment_tap_gcc.tests.common import TapCommon

CONTROLLER_LOGGER = "odoo.addons.payment_tap_gcc.controllers.main"
MUTED_LOGGERS = (
    CONTROLLER_LOGGER,
    "odoo.addons.payment.utils",
    "odoo.addons.payment.models.payment_transaction",
    "odoo.http",
)


@tagged("post_install", "-at_install")
class TestProcessingFlows(TapCommon, PaymentHttpCommon):
    def _post_webhook(self, payment_data, signature=None, raw_data=None):
        if signature is None:
            signature = TapController._compute_signature(payment_data, self.secret_key)
        return self.url_open(
            self._build_url(TapController._webhook_url),
            data=raw_data if raw_data is not None else json.dumps(payment_data),
            headers={"Content-Type": "application/json", "hashstring": signature},
            method="POST",
        )

    def _return_from_checkout(self, **params):
        return self.url_open(
            self._build_url(TapController._return_url), params=params, allow_redirects=False,
        )

    # === SIGNATURE === #

    def test_signature_computation(self):
        """Test the signature against a string built by hand from Tap's documentation."""
        self.assertEqual(
            TapController._compute_signature(self.charge_data, self.secret_key),
            # printf '%s' "x_idchg_TS01x_amount11.125x_currencyKWDx_gateway_reference12345678901234
            # 5x_payment_reference3024241314271234567x_statusCAPTUREDx_created1735500000000" \
            # | openssl dgst -sha256 -hmac sk_test_dummy
            "95d2561a48c3abe1e32b1c3cf67df7f76691d60a147624b8ff3e8d221173ac04",
        )

    def test_signature_amount_uses_the_currency_decimals(self):
        def sign(**values):
            return TapController._compute_signature(dict(self.charge_data, **values), "key")

        self.assertEqual(sign(amount=1), sign(amount=1.0))
        self.assertEqual(sign(amount=1), sign(amount="1.000"))
        self.assertNotEqual(sign(amount=1.001), sign(amount=1))
        self.assertEqual(sign(amount=1.001, currency="SAR"), sign(amount=1, currency="SAR"))

    def test_signature_cannot_be_computed_without_amount_or_key(self):
        self.assertEqual(TapController._compute_signature(self.charge_data, ""), "")
        self.assertEqual(TapController._compute_signature({"id": "chg_1"}, "key"), "")

    # === WEBHOOK === #

    @mute_logger(*MUTED_LOGGERS)
    def test_webhook_confirms_transaction(self):
        self._disable_process_patcher()
        tx = self._create_charged_tx()
        response = self._post_webhook(self.charge_data)
        self.assertEqual(response.status_code, 200)
        self._run_processing()
        self.assertEqual(tx.state, "done")

    @mute_logger(*MUTED_LOGGERS)
    def test_duplicate_webhook_is_harmless(self):
        self._disable_process_patcher()
        tx = self._create_charged_tx()
        for _i in range(2):
            self.assertEqual(self._post_webhook(self.charge_data).status_code, 200)
            self._run_processing()
        self.assertEqual(tx.state, "done")

    @mute_logger(*MUTED_LOGGERS)
    def test_webhook_of_confirmed_transaction_is_not_queued(self):
        tx = self._create_done_tx()
        self.assertEqual(self._post_webhook(self.charge_data).status_code, 200)
        self.assertFalse(tx.payment_data_ids)
        self.assertEqual(self._post_webhook(self.charge_data, signature="x").status_code, 403)

    @mute_logger(*MUTED_LOGGERS)
    def test_webhook_with_invalid_signature_is_rejected(self):
        tx = self._create_charged_tx()
        for signature in ("", "invalid", "é"):
            with self.subTest(signature=signature):
                response = self._post_webhook(
                    self.charge_data, signature=signature.encode("latin-1"),
                )
                self.assertEqual(response.status_code, 403)
        self.assertFalse(tx.payment_data_ids)

    @mute_logger(*MUTED_LOGGERS)
    def test_tampered_webhook_is_rejected(self):
        self._create_charged_tx()
        signature = TapController._compute_signature(
            dict(self.charge_data, status="FAILED"), self.secret_key,
        )
        response = self._post_webhook(self.charge_data, signature=signature)
        self.assertEqual(response.status_code, 403)

    @mute_logger(*MUTED_LOGGERS)
    def test_genuine_webhook_cannot_be_replayed_for_another_transaction(self):
        """Test that a valid signature is not enough, as it doesn't cover the reference."""
        self._create_charged_tx()
        other_tx = self._create_charged_tx(reference="S00043")
        self._update_transaction(other_tx, provider_reference="chg_other")
        payment_data = dict(
            self.charge_data, reference=dict(self.charge_data["reference"], transaction="S00043"),
        )
        response = self._post_webhook(payment_data)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(other_tx.payment_data_ids)

    @mute_logger(*MUTED_LOGGERS)
    def test_webhook_without_secret_key_is_rejected(self):
        self._create_charged_tx()
        self.tap.tap_secret_key = False
        signature = TapController._compute_signature(self.charge_data, self.secret_key)
        self.assertEqual(self._post_webhook(self.charge_data, signature).status_code, 403)

    @mute_logger(*MUTED_LOGGERS)
    def test_malformed_webhook_is_rejected(self):
        for raw_data in ("", "not json", "[]", "null", "{}", '{"id": 1}'):
            with self.subTest(raw_data=raw_data):
                response = self._post_webhook({}, signature="x", raw_data=raw_data)
                self.assertEqual(response.status_code, 400)

    @mute_logger(*MUTED_LOGGERS)
    def test_webhook_of_unknown_transaction_is_acknowledged(self):
        for reference in ({"transaction": "unknown"}, {}, None):
            with self.subTest(reference=reference):
                response = self._post_webhook(dict(self.charge_data, reference=reference))
                self.assertEqual(response.status_code, 200)

    @mute_logger(*MUTED_LOGGERS)
    def test_refund_webhook_confirms_pending_refund(self):
        self._disable_process_patcher()
        tx = self._create_done_tx()
        with self._patch_api(return_value=dict(self.refund_data, status="PENDING")):
            refund_tx = tx._refund()
        self._run_processing()
        self.assertEqual(refund_tx.state, "pending")
        self.assertEqual(self._post_webhook(self.refund_data).status_code, 200)
        self._run_processing()
        self.assertEqual(refund_tx.state, "done")

    @mute_logger(*MUTED_LOGGERS)
    def test_refund_webhook_received_before_processing_is_verified(self):
        tx = self._create_done_tx()
        with self._patch_api(return_value=dict(self.refund_data, status="PENDING")):
            refund_tx = tx._refund()
        self.assertFalse(refund_tx.provider_reference)

        with self._patch_api(side_effect=ValidationError("Unavailable")):
            self.assertEqual(self._post_webhook(self.refund_data).status_code, 503)
        forged_data = dict(self.refund_data, reference={"merchant": "another"})
        with self._patch_api(return_value=forged_data):
            self.assertEqual(self._post_webhook(self.refund_data).status_code, 403)
        self.assertEqual(len(refund_tx.payment_data_ids), 1)
        with self._patch_api(return_value=self.refund_data):
            self.assertEqual(self._post_webhook(self.refund_data).status_code, 200)
        self.assertEqual(len(refund_tx.payment_data_ids), 2)

    # === RETURN FROM CHECKOUT === #

    @mute_logger(*MUTED_LOGGERS)
    def test_return_from_checkout_fetches_the_status(self):
        self._disable_process_patcher()
        tx = self._create_charged_tx()
        with self._patch_api(return_value=self.charge_data) as api_mock:
            response = self._return_from_checkout(tap_id=self.charge_id)
        self.assertEqual(api_mock.call_args.args, ("GET", f"charges/{self.charge_id}"))
        self.assertTrue(response.headers["Location"].endswith("/payment/status"))
        self._run_processing()
        self.assertEqual(tx.state, "done")

    @mute_logger(*MUTED_LOGGERS)
    def test_return_from_checkout_never_trusts_the_query_string(self):
        self._disable_process_patcher()
        tx = self._create_charged_tx()
        with self._patch_api(return_value=dict(self.charge_data, status="DECLINED")):
            self._return_from_checkout(tap_id=self.charge_id, status="CAPTURED")
        self._run_processing()
        self.assertEqual(tx.state, "error")

    @mute_logger(*MUTED_LOGGERS)
    def test_return_from_checkout_always_redirects(self):
        self._create_charged_tx()
        with self._patch_api(side_effect=ValidationError("Unavailable")) as api_mock:
            for params in ({}, {"tap_id": "x"}, {"tap_id": "chg_x"}, {"tap_id": self.charge_id}):
                with self.subTest(params=params):
                    response = self._return_from_checkout(**params)
                    self.assertTrue(response.headers["Location"].endswith("/payment/status"))
        self.assertEqual(api_mock.call_count, 1)

    @mute_logger(*MUTED_LOGGERS)
    def test_return_from_checkout_skips_confirmed_transactions(self):
        self._create_done_tx()
        with self._patch_api() as api_mock:
            self._return_from_checkout(tap_id=self.charge_id)
        api_mock.assert_not_called()
