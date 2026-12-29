# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

import hashlib
import hmac

from werkzeug.exceptions import BadRequest, Forbidden, ServiceUnavailable

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.const import CURRENCY_MINOR_UNITS
from odoo.addons.payment.logging import get_payment_logger

_logger = get_payment_logger(__name__)


class TapController(http.Controller):
    _return_url = "/payment/tap/return"
    _webhook_url = "/payment/tap/webhook"

    @http.route(
        _return_url,
        type="http",
        auth="public",
        methods=["GET", "POST"],
        csrf=False,
        save_session=False,
    )
    def tap_return_from_checkout(self, **data):
        """Process the payment data after the customer is redirected from Tap.

        The query string only holds the ID of the charge and can be forged. It is used to find the
        transaction, whose status is then fetched from the API.

        The route is flagged with `save_session=False` to prevent Odoo from assigning a new session
        to the customer if the browser doesn't include the session cookie in the redirection request.

        :param dict data: The payment data (only `tap_id`).
        """
        charge_id = data.get("tap_id")
        _logger.info("Handling redirection from Tap for charge %s.", charge_id)
        tx_sudo = request.env["payment.transaction"].sudo()._tap_search_by_charge_id(charge_id)
        # Transactions that are already confirmed don't need an additional API request.
        if tx_sudo and tx_sudo.state != "done":
            try:
                tx_sudo._record(tx_sudo._tap_fetch_payment_data(tx_sudo.provider_reference))
            except ValidationError:
                # The webhook or the synchronization cron will update the transaction.
                _logger.error("Unable to fetch the status of transaction %s.", tx_sudo.reference)
        return request.redirect("/payment/status")

    @http.route(
        _webhook_url,
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        save_session=False,
    )
    def tap_webhook(self):
        """Process the payment data sent by Tap to the webhook.

        See https://developers.tap.company/docs/webhook.

        :return: An empty string to acknowledge the notification.
        :rtype: str
        :raise BadRequest: If the notification is malformed.
        :raise Forbidden: If the notification is not authentic.
        :raise ServiceUnavailable: If the payment data could not be verified with Tap.
        """
        try:
            payment_data = request.get_json_data()
        except ValueError:
            raise BadRequest from None
        if not isinstance(payment_data, dict) or not isinstance(payment_data.get("id"), str):
            raise BadRequest

        tap_id = payment_data["id"]
        _logger.info(
            "Notification received from Tap for %s with status %s.",
            tap_id,
            payment_data.get("status"),
        )
        tx_sudo = (
            request.env["payment.transaction"].sudo()._search_by_reference("tap", payment_data)
        )
        if not tx_sudo:
            return ""  # Acknowledge notifications of unknown transactions.

        # Check the authenticity of the notification.
        received_signature = request.httprequest.headers.get("hashstring") or ""
        if not received_signature.isascii():  # Not supported by the comparison of signatures.
            raise Forbidden
        expected_signature = self._compute_signature(
            payment_data, tx_sudo.provider_id._tap_get_secret_key(),
        )
        payment_utils.verify_signature(received_signature, expected_signature)

        # The signature covers neither the reference of the transaction nor the charge of a refund.
        # Make sure that a genuine notification is not replayed for another transaction.
        if tx_sudo.provider_reference:
            if tx_sudo.provider_reference != tap_id:
                _logger.warning(
                    "Received %s for transaction %s, which is linked to %s.",
                    tap_id,
                    tx_sudo.reference,
                    tx_sudo.provider_reference,
                )
                raise Forbidden
        else:  # The response to the refund request is still waiting to be processed.
            try:
                payment_data = tx_sudo._tap_fetch_payment_data(tap_id)
            except ValidationError as error:
                raise ServiceUnavailable from error
            if tx_sudo._extract_reference("tap", payment_data) != tx_sudo.reference:
                raise Forbidden

        # Nothing can change a confirmed transaction. Not recording duplicate notifications avoids
        # concurrent updates, as Tap and the customer's browser often reach Odoo at the same time.
        if tx_sudo.state != "done":
            tx_sudo._record(payment_data)
        return ""  # Acknowledge the notification.

    @staticmethod
    def _compute_signature(payment_data, secret_key):
        """Compute the signature of the payment data.

        See https://developers.tap.company/docs/webhook.

        :param dict payment_data: The payment data of a charge or a refund.
        :param str secret_key: The secret key of the provider handling the transaction.
        :return: The computed signature, or an empty string if it cannot be computed.
        :rtype: str
        """
        currency_code = payment_data.get("currency") or ""
        try:
            amount = f"{float(payment_data['amount']):.{CURRENCY_MINOR_UNITS.get(currency_code, 2)}f}"
        except (KeyError, TypeError, ValueError):
            return ""
        if not secret_key:
            return ""

        def get_value(key, subkey):
            nested_data = payment_data.get(key)
            value = nested_data.get(subkey) if isinstance(nested_data, dict) else None
            return "" if value is None else value

        signing_string = (
            f"x_id{payment_data.get('id')}"
            f"x_amount{amount}"
            f"x_currency{currency_code}"
            f"x_gateway_reference{get_value('reference', 'gateway')}"
            f"x_payment_reference{get_value('reference', 'payment')}"
            f"x_status{payment_data.get('status')}"
            f"x_created{get_value('transaction', 'created')}"
        )
        return hmac.new(secret_key.encode(), signing_string.encode(), hashlib.sha256).hexdigest()
