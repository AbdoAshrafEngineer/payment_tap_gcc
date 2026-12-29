# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment_tap_gcc import const
from odoo.addons.payment_tap_gcc.tests.common import TapCommon

TX_LOGGER = "odoo.addons.payment.models.payment_transaction"
TAP_TX_LOGGER = "odoo.addons.payment_tap_gcc.models.payment_transaction"


@tagged("post_install", "-at_install")
class TestPaymentTransaction(TapCommon):
    # === CHARGE REQUEST === #

    def test_charge_payload(self):
        self.partner.write({"country_id": self.env.ref("base.kw").id, "phone": "+965 5000 1234"})
        self.tap.tap_merchant_id = " 1234 "
        payload = self._create_transaction("redirect")._tap_prepare_charge_payload()
        base_url = self.tap.get_base_url()
        self.assertDictEqual(
            payload,
            {
                "amount": 11.125,
                "currency": "KWD",
                "customer_initiated": True,
                "threeDSecure": True,
                "save_card": False,
                "description": self.reference,
                "reference": {"transaction": self.reference, "order": self.reference},
                "customer": {
                    "first_name": "Norbert",
                    "last_name": "Buyer",
                    "email": "norbert.buyer@example.com",
                    "phone": {"country_code": "965", "number": "50001234"},
                },
                "source": {"id": "src_kw.knet"},
                "post": {"url": f"{base_url}/payment/tap/webhook"},
                "redirect": {"url": f"{base_url}/payment/tap/return"},
                "merchant": {"id": "1234"},
            },
        )

    def test_every_primary_payment_method_has_a_source(self):
        codes = set(self.tap.primary_payment_method_ids.mapped("code"))
        self.assertEqual(codes, set(const.SOURCE_ID_MAPPING))

    def test_amount_is_rounded_to_the_currency_decimals(self):
        self.currency_sar.rounding = 0.001
        tx = self._create_transaction("redirect", currency_id=self.currency_sar.id, amount=10.129)
        self.assertEqual(tx._tap_round_amount(tx.amount), 10.12)

    def test_phone_payload(self):
        kuwait, saudi = self.env.ref("base.kw"), self.env.ref("base.sa")
        for phone, country, expected in (
            ("+965 5000 1234", kuwait, ("965", "50001234")),
            ("00965-50001234", kuwait, ("965", "50001234")),
            ("(+965) 50001234", kuwait, ("965", "50001234")),
            ("5000 1234", kuwait, ("965", "50001234")),
            ("0501234567", saudi, ("966", "501234567")),
            ("+966 (0)50 123 4567", saudi, ("966", "501234567")),
            ("٠٥٠١٢٣٤٥٦٧", saudi, ("966", "501234567")),
            ("+20 100 123 4567", saudi, None),  # Another country
            ("123", saudi, None),
            ("not a number", saudi, None),
            (False, saudi, None),
            ("0501234567", self.env["res.country"], None),
        ):
            with self.subTest(phone=phone, country=country.code):
                self.partner.write({"phone": phone, "country_id": country.id})
                tx = self._create_transaction("redirect", reference=f"phone {phone} {country.id}")
                payload = tx._tap_prepare_phone_payload()
                if expected:
                    self.assertEqual((payload["country_code"], payload["number"]), expected)
                else:
                    self.assertFalse(payload)

    def test_customer_payload_without_contact_details(self):
        tx = self._create_transaction("redirect")
        self._update_transaction(tx, partner_name=False, partner_email=False, partner_phone=False)
        self.assertEqual(tx._tap_prepare_customer_payload(), {"first_name": "Customer"})
        self._update_transaction(tx, partner_name="   ", partner_email="a@example.com")
        self.assertEqual(
            tx._tap_prepare_customer_payload(),
            {"first_name": "a@example.com", "email": "a@example.com"},
        )
        self._update_transaction(tx, partner_name="محمد", partner_email=False)
        self.assertEqual(tx._tap_prepare_customer_payload(), {"first_name": "محمد"})

    @mute_logger(TX_LOGGER)
    def test_redirect_form_values(self):
        tx = self._create_transaction("redirect")
        with self._patch_api(return_value=dict(self.charge_data, status="INITIATED")):
            processing_values = tx._get_processing_values()
        form = self._extract_values_from_html_form(processing_values["redirect_form_html"])
        self.assertEqual(form["method"], "get")
        self.assertTrue(form["action"].startswith("https://checkout.example.com/pay"))
        # Values are decoded, and blank values are kept.
        self.assertEqual(form["inputs"], {"token": "abc+1", "view": "", "chg": "1"})
        self.assertEqual(tx.provider_reference, self.charge_id)
        self.assertEqual(tx.state, "draft")

    @mute_logger(TX_LOGGER)
    def test_failed_charge_request_sets_transaction_in_error(self):
        tx = self._create_transaction("redirect")
        with self._patch_api(side_effect=ValidationError("Invalid currency")):
            processing_values = tx._get_processing_values()
        self.assertEqual(processing_values["state"], "error")
        self.assertIn("Invalid currency", processing_values["state_message"])

    @mute_logger(TX_LOGGER)
    def test_charge_refused_right_away_sets_transaction_in_error(self):
        for index, response in enumerate((
            {},
            {"id": "chg_1", "transaction": None, "response": None},
            {
                "id": "chg_1",
                "status": "RESTRICTED",
                "transaction": {},
                "response": {"code": "701", "message": "Restricted"},
            },
        )):
            with self.subTest(response=response):
                tx = self._create_transaction("redirect", reference=f"refused-{index}")
                with self._patch_api(return_value=response):
                    tx._get_processing_values()
                self.assertEqual(tx.state, "error")
        self.assertIn("Restricted (701)", tx.state_message)

    @mute_logger(TX_LOGGER)
    def test_amount_below_minimum_is_not_sent(self):
        tx = self._create_transaction("redirect", amount=0.05)
        with self._patch_api() as api_mock:
            tx._get_processing_values()
        api_mock.assert_not_called()
        self.assertEqual(tx.state, "error")

    # === CHARGE PROCESSING === #

    def _process(self, tx, payment_data):
        self._disable_process_patcher()
        tx._record(payment_data)
        self._run_processing()
        self.assertFalse(tx.payment_data_ids, "The payment data should have been processed.")

    @mute_logger(TX_LOGGER, TAP_TX_LOGGER)
    def test_every_charge_status(self):
        for expected_state, statuses in const.CHARGE_STATUS_MAPPING.items():
            for status in statuses | {status.lower() for status in statuses}:
                with self.subTest(status=status):
                    tx = self._create_charged_tx(reference=f"charge-{status}")
                    self._process(tx, dict(self.charge_data, status=status))
                    self.assertEqual(tx.state, expected_state)

    @mute_logger(TX_LOGGER, TAP_TX_LOGGER)
    def test_unknown_or_missing_status_sets_transaction_in_error(self):
        for status in ("WHATEVER", None):
            with self.subTest(status=status):
                tx = self._create_charged_tx(reference=f"charge-{status}")
                self._process(tx, dict(self.charge_data, status=status))
                self.assertEqual(tx.state, "error")

    @mute_logger(TX_LOGGER)
    def test_decline_reason_is_stored(self):
        tx = self._create_charged_tx()
        response = {"code": "505", "message": "Declined, Insufficient Funds"}
        self._process(tx, dict(self.charge_data, status="DECLINED", response=response))
        self.assertEqual(tx.state_message, "Declined, Insufficient Funds (505)")

    @mute_logger(TX_LOGGER)
    def test_late_capture_confirms_failed_transaction(self):
        for state in ("cancel", "error"):
            with self.subTest(state=state):
                tx = self._create_charged_tx(reference=f"late-{state}")
                self._update_transaction(tx, state=state)
                self._process(tx, self.charge_data)
                self.assertEqual(tx.state, "done")

    @mute_logger(TX_LOGGER)
    def test_outdated_status_does_not_revert_confirmation(self):
        tx = self._create_done_tx()
        for status in ("INITIATED", "CANCELLED", "FAILED", "CAPTURED"):
            self._process(tx, dict(self.charge_data, status=status))
            self.assertEqual(tx.state, "done")

    @mute_logger(TX_LOGGER)
    def test_amount_or_currency_mismatch_sets_transaction_in_error(self):
        for index, values in enumerate((
            {"amount": 1.0},
            {"amount": None},
            {"currency": "SAR"},
            {"currency": None},
        )):
            with self.subTest(values=values):
                tx = self._create_charged_tx(reference=f"mismatch-{index}")
                self._process(tx, dict(self.charge_data, **values))
                self.assertEqual(tx.state, "error")

    @mute_logger(TX_LOGGER)
    def test_payment_method_is_updated(self):
        card = self.env.ref("payment_tap_gcc.payment_method_card")
        for name, expected in (
            ("VISA", "visa"),
            ("AMERICAN_EXPRESS", "amex"),
            ("MADA", "mada"),
            ("APPLE_PAY", "apple_pay"),
            ("SOMETHING_NEW", "card"),
            (None, "card"),
        ):
            with self.subTest(name=name):
                tx = self._create_charged_tx(reference=f"pm-{name}", payment_method_id=card.id)
                self._process(tx, dict(self.charge_data, source={"payment_method": name}))
                self.assertEqual(tx.payment_method_code, expected)
        tx = self._create_charged_tx(reference="pm-none", payment_method_id=card.id)
        self._process(tx, dict(self.charge_data, source=None))
        self.assertEqual(tx.payment_method_code, "card")

    @mute_logger(TX_LOGGER)
    def test_refund_data_never_confirm_a_payment(self):
        tx = self._create_charged_tx()
        self._process(tx, self.refund_data)
        self.assertEqual(tx.state, "error")

    # === REFUNDS === #

    @mute_logger(TX_LOGGER)
    def test_refund_request(self):
        tx = self._create_done_tx()
        with self._patch_api(return_value=self.refund_data) as api_mock:
            refund_tx = tx._refund(amount_to_refund=1.125)
        payload = api_mock.call_args.kwargs["json"]
        self.assertEqual(api_mock.call_args.args, ("POST", "refunds/"))
        self.assertEqual(payload["charge_id"], self.charge_id)
        self.assertEqual(payload["amount"], 1.125)
        self.assertEqual(payload["reason"], "requested_by_customer")
        self.assertEqual(payload["reference"]["merchant"], refund_tx.reference)
        self.assertEqual(refund_tx.amount, -1.125)
        self.assertEqual(len(refund_tx.payment_data_ids), 1)

    @mute_logger(TX_LOGGER)
    def test_every_refund_status(self):
        self._disable_process_patcher()
        tx = self._create_done_tx()
        for state, statuses in const.REFUND_STATUS_MAPPING.items():
            for status in statuses:
                with self.subTest(status=status):
                    data = dict(self.refund_data, id=f"re_{status}", status=status)
                    with self._patch_api(return_value=data):
                        refund_tx = tx._refund()
                    self._run_processing()
                    self.assertEqual(refund_tx.state, state)
                    self.assertEqual(refund_tx.provider_reference, f"re_{status}")
        self.assertEqual(tx.state, "done")

    @mute_logger(TX_LOGGER)
    def test_rejected_refund_request_sets_refund_in_error(self):
        tx = self._create_done_tx()
        with self._patch_api(side_effect=ValidationError("Insufficient balance")):
            refund_tx = tx._refund()
        self.assertEqual(refund_tx.state, "error")
        self.assertEqual(tx.state, "done")

    @mute_logger(TX_LOGGER)
    def test_idempotency_key_prevents_double_refund_after_timeout(self):
        def get_key(mock):
            return mock.call_args.kwargs["json"]["reference"]["idempotent"]

        self._disable_process_patcher()
        tx = self._create_done_tx()
        with self._patch_api(side_effect=ValidationError("Timeout")) as api_mock:
            tx._refund(amount_to_refund=1)
        timeout_key = get_key(api_mock)

        # The same refund is requested again after the failure.
        with self._patch_api(return_value=dict(self.refund_data, amount=1)) as api_mock:
            tx._refund(amount_to_refund=1)
        self.assertEqual(get_key(api_mock), timeout_key)

        # A second and legitimate refund of the same amount, even before processing the first one.
        with self._patch_api(
            return_value=dict(self.refund_data, id="re_TS02", amount=1),
        ) as api_mock:
            tx._refund(amount_to_refund=1)
        self.assertNotEqual(get_key(api_mock), timeout_key)
        self._run_processing()
        self.assertEqual(
            sorted(tx.child_transaction_ids.mapped("state")), ["done", "done", "error"],
        )

    @mute_logger(TX_LOGGER)
    def test_same_tap_refund_is_not_counted_twice(self):
        self._disable_process_patcher()
        tx = self._create_done_tx()
        with self._patch_api(return_value=self.refund_data):
            refund_txs = tx._refund() + tx._refund()
        self._run_processing()
        self.assertEqual(refund_txs.mapped("state"), ["done", "error"])

    # === SYNCHRONIZATION === #

    def _run_synchronization(self):
        self._run_cron_job("payment_tap_gcc.synchronize_cron")

    def _make_older(self, tx, **delta):
        self.env.cr.execute(
            "UPDATE payment_transaction SET create_date = %s WHERE id = %s",
            [fields.Datetime.now() - timedelta(**delta), tx.id],
        )
        tx.invalidate_recordset(["create_date"])

    @mute_logger(TX_LOGGER)
    def test_cron_confirms_transaction_when_notifications_are_lost(self):
        self._disable_process_patcher()
        tx = self._create_charged_tx()
        self._make_older(tx, minutes=20)
        with self._patch_api(return_value=self.charge_data) as api_mock:
            self._run_synchronization()
        self.assertEqual(api_mock.call_args.args, ("GET", f"charges/{self.charge_id}"))
        self._run_processing()
        self.assertEqual(tx.state, "done")

    def test_cron_ignores_irrelevant_transactions(self):
        recent_tx = self._create_charged_tx(reference="recent")
        old_tx = self._create_charged_tx(reference="old")
        done_tx = self._create_done_tx(reference="done")
        unsent_tx = self._create_transaction("redirect", reference="unsent")
        live_tx = self._update_transaction(self._create_charged_tx(reference="live"), is_live=True)
        queued_tx = self._create_charged_tx(reference="queued")
        self._make_older(old_tx, days=3)
        for tx in (done_tx, unsent_tx, live_tx, queued_tx):
            self._make_older(tx, minutes=20)
        self.env["payment.data"].create({
            "transaction_id": queued_tx.id,
            "payload": self.charge_data,
        })
        with self._patch_api(return_value=self.charge_data) as api_mock:
            self._run_synchronization()
        api_mock.assert_not_called()
        self.assertEqual(recent_tx.state, "draft")

    def test_cron_does_not_queue_unfinished_payments(self):
        tx = self._create_charged_tx()
        self._make_older(tx, minutes=20)
        with self._patch_api(return_value=dict(self.charge_data, status="INITIATED")):
            self._run_synchronization()
        self.assertFalse(tx.payment_data_ids)

    @mute_logger(TAP_TX_LOGGER)
    def test_cron_continues_after_an_error(self):
        failing_tx = self._create_charged_tx(reference="failing")
        other_tx = self._create_charged_tx(reference="other")
        for tx in (failing_tx, other_tx):
            self._make_older(tx, minutes=20)
        with self._patch_api(side_effect=[ValidationError("Error"), self.charge_data]):
            self._run_synchronization()
        self.assertEqual(len((failing_tx + other_tx).payment_data_ids), 1)

    @mute_logger(TX_LOGGER)
    def test_cron_follows_pending_refunds_for_weeks(self):
        self._disable_process_patcher()
        tx = self._create_done_tx()
        with self._patch_api(return_value=dict(self.refund_data, status="PENDING")):
            refund_tx = tx._refund()
        self._run_processing()
        self.assertEqual(refund_tx.state, "pending")
        self._make_older(refund_tx, days=20)
        with self._patch_api(return_value=self.refund_data) as api_mock:
            self._run_synchronization()
        self.assertEqual(api_mock.call_args.args, ("GET", f"refunds/{self.refund_id}"))
        self._run_processing()
        self.assertEqual(refund_tx.state, "done")
