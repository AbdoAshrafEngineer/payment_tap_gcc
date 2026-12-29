# Tap Payments Gateway for Odoo 20

Free payment provider for [Tap Payments](https://www.tap.company), for Odoo 20 Community and
Enterprise (Odoo.sh or on-premise). This is an independent module, not an official Tap product.

## Features

- Redirection to Tap's payment page from eCommerce, invoices, sales orders and payment links.
- Cards, mada, KNET, Benefit, NAPS/QPay and OmanNet by default. Apple Pay, Google Pay, STC Pay,
  Tabby, Tamara and a page with all the methods of the account can be enabled.
- Local debit networks are only offered in their own currency.
- Full and partial refunds from Odoo.
- Signed webhooks, protected against tampering and replay.
- Synchronization every 30 minutes if a notification is lost or the customer closes the browser.
- English and Arabic, including the language of Tap's payment page.

## Configuration

1. Get your secret key from the Tap dashboard.
2. In Odoo, open *Payment Providers* > *Tap Payments* > *Configuration* and paste the secret key.
   Test mode needs an `sk_test_...` key and live mode an `sk_live_...` key.
3. Only enable the payment methods that are activated on your Tap account.
4. Publish the provider.

The webhook doesn't need to be configured in Tap: its URL is sent with each payment. The *web base
URL* of Odoo must be a public HTTPS address.

## Technical details

| | |
|---|---|
| API | [Charges](https://developers.tap.company/reference/charges) and [Refunds](https://developers.tap.company/reference/refunds) v2 |
| Flow | Redirection |
| Return URL | `/payment/tap/return` |
| Webhook URL | `/payment/tap/webhook` |
| Currencies | AED, BHD, EGP, EUR, GBP, JOD, KWD, OMR, QAR, SAR, USD |

Not supported: saved cards, subscriptions, manual capture, express checkout, and refunds made from
the Tap dashboard, which must be recorded manually in Odoo.

## Tests

    odoo-bin -d <database> -i payment_tap_gcc --test-tags /payment_tap_gcc --stop-after-init

## License

LGPL-3. Author: Abdelrahman Ashraf.
