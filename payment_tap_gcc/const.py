# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

API_URL = "https://api.tap.company/v2/"

# The currencies documented by Tap.
# See https://developers.tap.company/docs/webhook.
SUPPORTED_CURRENCIES = {
    "AED",
    "BHD",
    "EGP",
    "EUR",
    "GBP",
    "JOD",
    "KWD",
    "OMR",
    "QAR",
    "SAR",
    "USD",
}

# The minimum amount of a charge, whatever the currency.
# See https://developers.tap.company/reference/create-a-charge.
MINIMUM_AMOUNT = 0.1

# The codes of the payment methods to activate by default. Each local debit network is only offered
# to customers paying in the currency of that network.
DEFAULT_PAYMENT_METHOD_CODES = {"card", "mada", "knet", "benefit", "naps", "omannet"}

# Mapping of payment method codes to Tap source IDs.
# See https://developers.tap.company/reference/charges.
SOURCE_ID_MAPPING = {
    "tap": "src_all",
    "card": "src_card",
    "mada": "src_sa.mada",
    "knet": "src_kw.knet",
    "benefit": "src_bh.benefit",
    "naps": "src_qa.qpay",
    "omannet": "src_omannet",
    "apple_pay": "src_apple_pay",
    "google_pay": "src_google_pay",
    "stcpay": "src_sa.stcpay",
    "tabby": "src_tabby.installement",  # The typo is in Tap's API.
    "tamara": "src_tamara",
}

# Mapping of the payment method names found in the payment data to payment method codes. Names are
# normalized to lowercase letters and digits beforehand (e.g., "APPLE_PAY" -> "applepay").
PAYMENT_METHODS_MAPPING = {
    "visa": "visa",
    "mastercard": "mastercard",
    "amex": "amex",
    "americanexpress": "amex",
    "mada": "mada",
    "knet": "knet",
    "benefit": "benefit",
    "qpay": "naps",
    "naps": "naps",
    "omannet": "omannet",
    "applepay": "apple_pay",
    "googlepay": "google_pay",
    "stcpay": "stcpay",
    "tabby": "tabby",
    "tamara": "tamara",
}

# Mapping of transaction states to Tap charge statuses.
# See https://developers.tap.company/reference/charges.
CHARGE_STATUS_MAPPING = {
    "pending": {"INITIATED", "IN_PROGRESS"},
    "done": {"CAPTURED"},
    "cancel": {"ABANDONED", "CANCELLED", "CANCELED", "EXPIRED", "TIMEDOUT", "TIMED_OUT", "VOID"},
    "error": {"DECLINED", "FAILED", "RESTRICTED", "UNKNOWN"},
}

# Mapping of transaction states to Tap refund statuses. Refunds that timed out or whose status is
# unknown are kept pending on purpose: the money might have been sent back, and flagging them as
# failed would invite the user to refund the customer twice.
# See https://developers.tap.company/reference/refunds.
REFUND_STATUS_MAPPING = {
    "pending": {
        "ACCEPTED",
        "INITIATED",
        "IN_PROGRESS",
        "PENDING",
        "TIMEDOUT",
        "TIMED_OUT",
        "UNKNOWN",
    },
    "done": {"REFUNDED"},
    "cancel": {"CANCELLED", "CANCELED"},
    "error": {"DECLINED", "FAILED", "REJECTED", "RESTRICTED"},
}
