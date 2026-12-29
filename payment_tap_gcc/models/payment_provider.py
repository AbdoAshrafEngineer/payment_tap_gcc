# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

import requests

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import urls

from odoo.addons.payment_tap_gcc import const


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    code = fields.Selection(
        selection_add=[("tap", "Tap Payments")], ondelete={"tap": "set default"},
    )
    tap_secret_key = fields.Char(
        string="Tap Secret Key",
        help="The secret key of your Tap account: sk_test_... in test mode, sk_live_... in live"
        " mode. It is also used to check the authenticity of the notifications sent by Tap.",
        required_if_provider="tap",
        copy=False,
        groups="base.group_system",
    )
    tap_merchant_id = fields.Char(
        string="Tap Merchant ID",
        help="Only needed if your Tap account has several merchant IDs, for example one per"
        " country.",
        copy=False,
        groups="base.group_system",
    )

    # === COMPUTE METHODS === #

    def _compute_feature_support_fields(self):
        """Override of `payment` to enable additional features."""
        super()._compute_feature_support_fields()
        self.filtered(lambda p: p.code == "tap").support_refund = "partial"

    def _get_supported_currencies(self):
        """Override of `payment` to return the supported currencies."""
        supported_currencies = super()._get_supported_currencies()
        if self.code == "tap":
            supported_currencies = supported_currencies.filtered(
                lambda c: c.name in const.SUPPORTED_CURRENCIES,
            )
        return supported_currencies

    # === CONSTRAINT METHODS === #

    @api.constrains("code", "is_live", "tap_secret_key")
    def _check_tap_secret_key(self):
        """Check that the secret key matches the mode of the provider.

        This prevents charging real cards in test mode, confirming orders paid with test cards in
        live mode, and mixing up the secret key with the public key.
        """
        for provider in self.filtered(lambda p: p.code == "tap" and p.sudo().tap_secret_key):
            prefix = "sk_live_" if provider.is_live else "sk_test_"
            if not provider.sudo()._tap_get_secret_key().startswith(prefix):
                raise ValidationError(
                    self.env._(
                        "The Tap secret key must start with %(prefix)s when the provider is in"
                        " %(mode)s mode.",
                        prefix=prefix,
                        mode=self.env._("live") if provider.is_live else self.env._("test"),
                    ),
                )

    # === CRUD METHODS === #

    def _get_default_payment_method_codes(self):
        """Override of `payment` to return the default payment method codes."""
        self.ensure_one()
        if self.code != "tap":
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    def _get_reset_values(self):
        """Override of `payment` to supply the provider-specific credential values to reset."""
        if self.code != "tap":
            return super()._get_reset_values()
        return {"is_live": False, "tap_secret_key": None, "tap_merchant_id": None}

    # === REQUEST HELPERS === #

    def _tap_get_secret_key(self):
        """Return the secret key without the whitespaces that are often pasted along with it.

        :return: The secret key, if any.
        :rtype: str
        """
        self.ensure_one()
        return (self.tap_secret_key or "").strip()

    def _build_request_url(self, endpoint, **kwargs):
        """Override of `payment` to build the request URL."""
        if self.code != "tap":
            return super()._build_request_url(endpoint, **kwargs)
        return urls.urljoin(const.API_URL, endpoint.lstrip("/"))  # Keep the trailing slash.

    def _build_request_headers(self, *args, **kwargs):
        """Override of `payment` to build the request headers."""
        if self.code != "tap":
            return super()._build_request_headers(*args, **kwargs)

        secret_key = self._tap_get_secret_key()
        if not secret_key:
            raise ValidationError(self.env._("The secret key of Tap is not set."))
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {secret_key}",
            # The language of Tap's payment page.
            "lang_code": "ar" if (self.env.context.get("lang") or "").startswith("ar") else "en",
        }

    def _parse_response_error(self, response):
        """Override of `payment` to parse the error message."""
        if self.code != "tap":
            return super()._parse_response_error(response)
        content = response.json()
        errors = content.get("errors") if isinstance(content, dict) else None
        if not isinstance(errors, list):
            return response.text
        return "\n".join(
            f"{error.get('description') or error.get('message') or ''} ({error.get('code')})"
            for error in errors
            if isinstance(error, dict)
        )

    def _parse_response_content(self, response, **kwargs):
        """Override of `payment` to reject the responses that are not JSON objects."""
        if self.code != "tap":
            return super()._parse_response_content(response, **kwargs)
        try:
            content = response.json()
        except requests.exceptions.JSONDecodeError:
            content = None
        if not isinstance(content, dict):
            raise ValidationError(self.env._("Tap returned an invalid response."))
        return content
