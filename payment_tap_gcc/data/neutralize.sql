-- disable tap payment provider
UPDATE payment_provider
   SET tap_secret_key = NULL,
       tap_merchant_id = NULL;
