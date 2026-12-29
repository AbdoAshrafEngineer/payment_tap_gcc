# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

from unittest.mock import Mock, patch

import requests

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment_tap_gcc.tests.common import TapCommon

REQUEST_PATH = "odoo.addons.payment.models.payment_provider.requests.request"


@tagged("post_install", "-at_install")
class TestPaymentProvider(TapCommon):
    def _make_response(self, content, status_code=200):
        response = requests.Response()
        response.status_code = status_code
        response._content = content.encode()
        return response

    def test_incompatible_with_unsupported_currencies(self):
        providers = self.env["payment.provider"]._find_available_providers(
            self.company_id, self.partner.id, self.amount, currency_id=self.env.ref("base.AFN").id,
        )
        self.assertNotIn(self.tap, providers)

    def test_compatible_with_gulf_currencies(self):
        for code in ("AED", "BHD", "KWD", "OMR", "QAR", "SAR"):
            with self.subTest(currency=code):
                currency = self._enable_currency(code)
                providers = self.env["payment.provider"]._find_available_providers(
                    self.company_id, self.partner.id, self.amount, currency_id=currency.id,
                )
                self.assertIn(self.tap, providers)

    def test_local_networks_are_only_offered_in_their_currency(self):
        networks = {"mada", "knet", "benefit", "naps", "omannet"}
        for code, expected in (("KWD", {"knet"}), ("SAR", {"mada"}), ("USD", set())):
            with self.subTest(currency=code):
                payment_methods = self.env["payment.method"].search([
                    ("provider_id", "=", self.tap.id),
                    ("active", "=", True),
                    ("is_primary", "=", True),
                ])
                available = payment_methods.filtered(
                    lambda pm, code=code: (
                        not pm.supported_currency_ids
                        or code in pm.supported_currency_ids.mapped("name")
                    ),
                )
                self.assertEqual(set(available.mapped("code")) & networks, expected)

    def test_default_payment_methods_are_activated_on_install(self):
        active_codes = set(self.tap.payment_method_ids.filtered("active").mapped("code"))
        self.assertLessEqual({"card", "visa", "mastercard", "mada", "knet"}, active_codes)
        self.assertNotIn("tabby", active_codes)

    def test_secret_key_must_match_the_mode(self):
        for values in (
            {"tap_secret_key": "sk_live_dummy"},
            {"is_live": True},
            {"is_live": True, "tap_secret_key": "sk_test_dummy"},
            {"tap_secret_key": "pk_test_dummy"},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.tap.write(values)

    def test_secret_key_can_be_switched_along_with_the_mode(self):
        self.tap.write({"is_live": True, "tap_secret_key": " sk_live_dummy\n"})
        self.assertEqual(self.tap._tap_get_secret_key(), "sk_live_dummy")

    def test_secret_key_is_required_in_live_mode(self):
        with self.assertRaises(ValidationError):
            self.tap.write({"is_live": True, "tap_secret_key": False})

    def test_reset_credentials(self):
        self.tap.write({"is_live": True, "tap_secret_key": "sk_live_dummy"})
        self.tap.action_reset_credentials()
        self.assertFalse(self.tap.tap_secret_key)
        self.assertFalse(self.tap.is_live)

    def test_credentials_are_not_readable_by_internal_users(self):
        with self.assertRaises(AccessError):
            self.tap.with_user(self.internal_user).read(["tap_secret_key"])

    def test_credentials_are_not_copied(self):
        self.assertFalse(self.tap.copy().tap_secret_key)

    @mute_logger("odoo.addons.payment.models.payment_provider")
    def test_request_is_authenticated_and_localized(self):
        self.tap.tap_secret_key = "sk_test_dummy "
        with patch(REQUEST_PATH, return_value=self._make_response("{}")) as request_mock:
            self.tap.with_context(lang="ar_001")._send_api_request("GET", "charges/chg_1")
        self.assertEqual(
            request_mock.call_args.args, ("GET", "https://api.tap.company/v2/charges/chg_1"),
        )
        headers = request_mock.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer sk_test_dummy")
        self.assertEqual(headers["lang_code"], "ar")

    def test_request_url_keeps_the_trailing_slash(self):
        """Test that the URL matches the documented one, as redirections turn POST into GET."""
        self.assertEqual(
            self.tap._build_request_url("charges/"), "https://api.tap.company/v2/charges/",
        )

    def test_request_without_secret_key_raises(self):
        self.tap.tap_secret_key = False
        with patch(REQUEST_PATH, new=Mock()) as request_mock, self.assertRaises(ValidationError):
            self.tap._send_api_request("GET", "charges/chg_1")
        request_mock.assert_not_called()

    @mute_logger("odoo.addons.payment.models.payment_provider")
    def test_api_errors_are_parsed(self):
        for content, expected in (
            ('{"errors": [{"code": "1124", "description": "Source id is missing"}]}', "1124"),
            ('{"message": "oops"}', "oops"),
            ('["oops"]', "oops"),
            ("<html>Bad gateway</html>", "Bad gateway"),
        ):
            with (
                self.subTest(content=content),
                patch(REQUEST_PATH, return_value=self._make_response(content, 400)),
                self.assertRaisesRegex(ValidationError, expected),
            ):
                self.tap._send_api_request("POST", "charges/", json={})

    @mute_logger("odoo.addons.payment.models.payment_provider")
    def test_invalid_successful_responses_raise(self):
        for content in ("<html/>", "[]", ""):
            with (
                self.subTest(content=content),
                patch(REQUEST_PATH, return_value=self._make_response(content)),
                self.assertRaises(ValidationError),
            ):
                self.tap._send_api_request("POST", "charges/", json={})
