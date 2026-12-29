# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

import hashlib
import unicodedata
from datetime import timedelta
from urllib.parse import parse_qsl, urlsplit

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain
from odoo.tools import float_round, urls

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.const import CURRENCY_MINOR_UNITS
from odoo.addons.payment.logging import get_payment_logger
from odoo.addons.payment_tap_gcc import const
from odoo.addons.payment_tap_gcc.controllers.main import TapController

_logger = get_payment_logger(__name__)


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    # === PAYMENT FLOW === #

    def _get_specific_rendering_values(self, processing_values):
        """Override of `payment` to create the charge and return Tap-specific rendering values.

        Note: self.ensure_one() from `_get_processing_values`

        :param dict processing_values: The generic and specific processing values of the
                                       transaction.
        :return: The dict of provider-specific rendering values.
        :rtype: dict
        """
        if self.provider_code != "tap":
            return super()._get_specific_rendering_values(processing_values)

        if self.amount < const.MINIMUM_AMOUNT:
            self._set_error(
                self.env._(
                    "The amount is lower than the minimum of %(amount)s %(currency)s accepted by"
                    " Tap.",
                    amount=const.MINIMUM_AMOUNT,
                    currency=self.currency_id.name,
                ),
            )
            return {}

        try:
            charge_data = self._send_api_request(
                "POST", "charges/", json=self._tap_prepare_charge_payload(),
            )
        except ValidationError as error:
            self._set_error(str(error))
            return {}

        # The provider reference is set now to allow fetching the payment status after redirection.
        self.provider_reference = charge_data.get("id")
        checkout_url = self._tap_get_dict(charge_data, "transaction").get("url")
        if not self.provider_reference or not checkout_url:
            # Tap can refuse a charge right away with a successful response.
            self._set_error(
                self.env._(
                    "Tap did not return a payment page. %s", self._tap_get_message(charge_data),
                ),
            )
            return {}

        return {
            "api_url": checkout_url,
            "http_method": "get",
            # Browsers drop the query string of the action of GET forms; pass it as inputs instead.
            "url_params": dict(parse_qsl(urlsplit(checkout_url).query, keep_blank_values=True)),
        }

    def _tap_prepare_charge_payload(self):
        """Create the payload of the charge request based on the transaction values.

        See https://developers.tap.company/reference/create-a-charge.

        :return: The request payload.
        :rtype: dict
        """
        base_url = self.provider_id.get_base_url()
        payload = {
            "amount": self._tap_round_amount(self.amount),
            "currency": self.currency_id.name,
            "customer_initiated": True,
            "threeDSecure": True,
            "save_card": False,
            "description": self.reference,
            "reference": {"transaction": self.reference, "order": self.reference},
            "customer": self._tap_prepare_customer_payload(),
            "source": {"id": const.SOURCE_ID_MAPPING.get(self.payment_method_code, "src_all")},
            "post": {"url": urls.urljoin(base_url, TapController._webhook_url)},
            "redirect": {"url": urls.urljoin(base_url, TapController._return_url)},
        }
        if merchant_id := (self.provider_id.tap_merchant_id or "").strip():
            payload["merchant"] = {"id": merchant_id}
        return payload

    def _tap_prepare_customer_payload(self):
        """Create the customer payload.

        Tap requires at least a first name. The other values are only sent if they are known.

        :return: The customer payload.
        :rtype: dict
        """
        first_name = last_name = ""
        if (self.partner_name or "").strip():
            first_name, last_name = payment_utils.split_partner_name(self.partner_name)
        customer = {"first_name": first_name or self.partner_email or self.env._("Customer")}
        if last_name:
            customer["last_name"] = last_name
        if self.partner_email:
            customer["email"] = self.partner_email
        if phone := self._tap_prepare_phone_payload():
            customer["phone"] = phone
        return customer

    def _tap_prepare_phone_payload(self):
        """Split the phone number of the customer into a calling code and a national number.

        A wrong number makes Tap reject the payment, while a missing number does not. Hence, the
        phone number is left out if it cannot be split with certainty.

        :return: The phone payload, if any.
        :rtype: dict
        """
        # Convert other digits, such as the Arabic ones, to ASCII digits.
        phone = "".join(
            str(unicodedata.decimal(char)) if char.isdecimal() else char
            for char in (self.partner_phone or "").strip()
        )
        digits = "".join(char for char in phone if char.isdecimal())
        country_code = str(self.partner_country_id.phone_code or "")
        if not digits or not country_code:
            return {}

        is_international = phone.startswith(("+", "00", "(+", "(00"))
        if is_international:
            digits = digits.removeprefix("00")
            if not digits.startswith(country_code):  # The number is from another country.
                return {}
            digits = digits.removeprefix(country_code)
        national_number = digits.lstrip("0")
        if not 6 <= len(national_number) <= 12:
            return {}
        return {"country_code": country_code, "number": national_number}

    # === REFUND FLOW === #

    def _send_refund_request(self):
        """Override of `payment` to send a refund request to Tap."""
        if self.provider_code != "tap":
            return super()._send_refund_request()

        base_url = self.provider_id.get_base_url()
        refund_data = self._send_api_request(
            "POST",
            "refunds/",
            json={
                "charge_id": self.source_transaction_id.provider_reference,
                "amount": self._tap_round_amount(-self.amount),  # Refund amounts are negative.
                "currency": self.currency_id.name,
                "reason": "requested_by_customer",
                "description": self.reference,
                "reference": {
                    "merchant": self.reference,
                    "idempotent": self._tap_get_refund_idempotency_key(),
                },
                "post": {"url": urls.urljoin(base_url, TapController._webhook_url)},
            },
        )
        self._record(refund_data)
        return None

    def _tap_get_refund_idempotency_key(self):
        """Return a key allowing Tap to detect that a refund is requested twice.

        If the request times out, the customer might have been refunded even though the transaction
        is in error. The key only depends on the refunds that Tap acknowledged so that it is the
        same when the user tries again, but different for legitimate successive partial refunds.

        :return: The idempotency key.
        :rtype: str
        """
        acknowledged_refunds = (
            self.source_transaction_id.child_transaction_ids - self
        ).filtered(
            lambda tx: tx.operation == "refund" and (tx.provider_reference or tx.state != "error"),
        )
        # In sudo mode to read the database's UUID. It prevents collisions between databases.
        db_uuid = self.env["ir.config_parameter"].sudo().get_str("database.uuid")
        key = "|".join([
            db_uuid,
            self.source_transaction_id.provider_reference or "",
            str(self._tap_round_amount(-self.amount)),
            str(len(acknowledged_refunds)),
        ])
        return hashlib.sha256(key.encode()).hexdigest()[:32]

    # === PROCESSING === #

    @api.model
    def _extract_reference(self, provider_code, payment_data):
        """Override of `payment` to extract the reference from the payment data."""
        if provider_code != "tap":
            return super()._extract_reference(provider_code, payment_data)
        reference_data = self._tap_get_dict(payment_data, "reference")
        if self._tap_is_refund(payment_data):
            return reference_data.get("merchant")
        return reference_data.get("transaction")

    def _extract_amount_data(self, payment_data):
        """Override of `payment` to extract the amount and currency from the payment data."""
        if self.provider_code != "tap":
            return super()._extract_amount_data(payment_data)
        return {
            "amount": float(payment_data.get("amount") or 0),
            "currency_code": payment_data.get("currency"),
        }

    def _apply_updates(self, payment_data):
        """Override of `payment` to update the transaction based on the payment data."""
        if self.provider_code != "tap":
            super()._apply_updates(payment_data)
            return

        is_refund = self.operation == "refund"
        tap_id = payment_data.get("id")
        if is_refund != self._tap_is_refund(payment_data):
            self._set_error(self.env._("The payment data don't match the type of transaction."))
            return
        if is_refund and self._tap_is_known_refund(tap_id):
            self._set_error(self.env._("The refund %s is already registered in Odoo.", tap_id))
            return

        # Update the provider reference.
        self.provider_reference = tap_id or self.provider_reference

        # Update the payment method with the one that was selected on Tap's payment page.
        if not is_refund:
            method_name = self._tap_get_dict(payment_data, "source").get("payment_method") or ""
            method_name = "".join(char for char in str(method_name).lower() if char.isalnum())
            if method_code := const.PAYMENT_METHODS_MAPPING.get(method_name):
                payment_method = self.provider_id._get_pm_from_code(method_code)
                self.payment_method_id = payment_method or self.payment_method_id

        # Update the payment state.
        status = str(payment_data.get("status") or "").upper().replace(" ", "_")
        status_mapping = const.REFUND_STATUS_MAPPING if is_refund else const.CHARGE_STATUS_MAPPING
        message = self._tap_get_message(payment_data)
        if status in status_mapping["pending"]:
            self._set_pending()
        elif status in status_mapping["done"]:
            # The confirmation can arrive after a cancellation, e.g., if the bank responded late.
            self._set_done(extra_allowed_states=("cancel",))
        elif status in status_mapping["cancel"]:
            self._set_canceled(message)
        elif status in status_mapping["error"]:
            self._set_error(message)
        else:
            _logger.warning(
                "Received data with invalid payment status (%s) for transaction %s.",
                status,
                self.reference,
            )
            self._set_error(self.env._("Received data with invalid payment status: %s.", status))

    def _tap_is_known_refund(self, refund_id):
        """Return whether the refund is already linked to another transaction.

        :param str refund_id: The ID of the refund on Tap.
        :rtype: bool
        """
        return bool(
            refund_id
            and self.source_transaction_id.child_transaction_ids.filtered(
                lambda tx: tx != self and tx.provider_reference == refund_id,
            ),
        )

    # === SYNCHRONIZATION === #

    @api.model
    def _tap_search_by_charge_id(self, charge_id):
        """Search the transaction linked to the given charge.

        :param str charge_id: The ID of the charge on Tap.
        :return: The transaction, if found.
        :rtype: payment.transaction
        """
        if not isinstance(charge_id, str) or not charge_id.startswith("chg_"):
            return self.browse()
        return self.search(
            [("provider_reference", "=", charge_id), ("provider_code", "=", "tap")], limit=1,
        )

    def _tap_fetch_payment_data(self, tap_id):
        """Fetch the data of a charge or refund from the API.

        Note: self.ensure_one()

        :param str tap_id: The ID of the charge or refund on Tap.
        :return: The payment data.
        :rtype: dict
        :raise ValidationError: If the request fails.
        """
        self.ensure_one()
        endpoint = "refunds" if self.operation == "refund" else "charges"
        return self._send_api_request("GET", f"{endpoint}/{tap_id}")

    @api.model
    def _cron_tap_synchronize(self):
        """Fetch the status of the unfinished transactions.

        This is a safety net for customers who close their browser before being redirected and for
        notifications that never arrive, e.g., because the server was down.

        :rtype: None
        """
        now = fields.Datetime.now()
        base_domain = Domain([
            ("provider_code", "=", "tap"),
            ("provider_reference", "!=", False),
            ("state", "in", ("draft", "pending")),
            ("create_date", "<=", now - timedelta(minutes=15)),
        ])
        # Payment pages expire after an hour at most, but banks can take weeks to process refunds.
        txs = self.search(
            base_domain
            & (
                Domain("create_date", ">=", now - timedelta(days=2))
                | Domain([
                    ("operation", "=", "refund"),
                    ("create_date", ">=", now - timedelta(days=30)),
                ])
            ),
        )
        IrCron = self.env["ir.cron"]
        IrCron._commit_progress(remaining=len(txs))
        for tx in txs:
            # Transactions made before the switch to another mode are unknown to the new API key.
            if tx.is_live == tx.provider_id.is_live and not tx.payment_data_ids:
                try:
                    payment_data = tx._tap_fetch_payment_data(tx.provider_reference)
                except ValidationError as error:
                    _logger.warning(
                        "Unable to synchronize transaction %s: %s", tx.reference, error,
                    )
                else:
                    mapping = (
                        const.REFUND_STATUS_MAPPING
                        if tx.operation == "refund"
                        else const.CHARGE_STATUS_MAPPING
                    )
                    if payment_data.get("status") not in mapping["pending"]:
                        tx._record(payment_data)
            if not IrCron._commit_progress(processed=1):  # The cron job might be killed soon.
                return

    # === HELPERS === #

    def _tap_round_amount(self, amount):
        """Round the amount to the number of decimals that Tap expects for the currency.

        :param float amount: The amount to round.
        :return: The rounded amount.
        :rtype: float
        """
        decimal_places = CURRENCY_MINOR_UNITS.get(
            self.currency_id.name, self.currency_id.decimal_places,
        )
        return float_round(amount, precision_digits=decimal_places, rounding_method="DOWN")

    @api.model
    def _tap_is_refund(self, payment_data):
        """Return whether the payment data describe a refund rather than a charge."""
        return payment_data.get("object") == "refund" or str(payment_data.get("id")).startswith(
            "re_",
        )

    @api.model
    def _tap_get_dict(self, payment_data, key):
        """Return a nested dict of the payment data, or an empty dict if it is null or missing."""
        value = payment_data.get(key)
        return value if isinstance(value, dict) else {}

    @api.model
    def _tap_get_message(self, payment_data):
        """Return the message explaining the status of the payment.

        :param dict payment_data: The payment data sent by Tap.
        :rtype: str
        """
        response_data = self._tap_get_dict(payment_data, "response")
        message = response_data.get("message") or payment_data.get("status") or ""
        if code := response_data.get("code"):
            message = f"{message} ({code})"
        return message
