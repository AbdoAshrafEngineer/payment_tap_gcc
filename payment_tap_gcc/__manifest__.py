# Part of payment_tap_gcc. See LICENSE file for full copyright and licensing details.

{
    "name": "Tap Payments Gateway",
    "version": "20.0.1.0.0",
    "category": "Accounting/Payment Providers",
    "sequence": 350,
    "summary": "Free Tap Payments gateway for Saudi Arabia, UAE, Kuwait, Bahrain, Qatar and Oman:"
    " cards, mada, KNET, Benefit, NAPS/QPay, OmanNet, refunds and signed webhooks.",
    "description": " ",  # Non-empty string to avoid loading the README file.
    "author": "Abdelrahman Ashraf",
    "website": "https://edu-abdelrahman-ashraf.odoo.com",
    "support": "abdelrahman.ashraf.engineer@gmail.com",
    "depends": ["payment"],
    "data": [
        "views/payment_provider_views.xml",
        "data/payment_provider_data.xml",
        "data/payment_method_data.xml",
        "data/ir_cron_data.xml",
    ],
    "images": ["static/description/banner.png"],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "license": "LGPL-3",
}
