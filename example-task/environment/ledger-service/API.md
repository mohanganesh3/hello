# Ledger API

The ledger records the charges our shop, our apps and our stores take. It's internal: only our own services call it.

Every request to `/v1/charges` needs an `Authorization: Bearer <token>` header, with the calling service's token from `ledger.ini`. Every response is JSON and carries an `X-Request-Id` header, the ID the logs give the request as `req=`.

## POST /v1/charges

Records a charge. The body is a JSON object with:

- `account`: the account charged, `acct_` followed by 12 lower-case hex digits, such as `acct_3f9a07c21b4e`.
- `amount`: the amount in the currency's major unit, as a string, such as `"12.50"`. It has at most as many decimal places as the currency: 2 for CHF, EUR, GBP, SEK and USD, and none for JPY.
- `currency`: the currency's three-letter ISO 4217 code, in any letter case, such as `"EUR"` or `"eur"`. The ledger takes CHF, EUR, GBP, JPY, SEK and USD.

It answers `201` with the charge:

```json
{"id": "ch_5b1f0c9e7a2d4e81", "account": "acct_3f9a07c21b4e", "amount_minor": 1250, "currency": "EUR", "created_at": "2026-11-03T09:14:03.512Z"}
```

`amount_minor` is the amount in the currency's minor unit: cents for EUR, so `"12.50"` is `1250`, and yen for JPY, so `"1200"` is `1200`. `currency` is always given in upper case.

It answers `400` for a body that breaks these rules, `401` for a missing, unknown or expired token, and `503` during a maintenance window, when writes are paused.

## GET /v1/charges/{id}

Answers `200` with the charge, as above, or `404` if there's no charge with that ID.

## GET /v1/charges?account={account}&limit={limit}

Answers `200` with `{"charges": [...]}`: the account's charges, newest first, at most `limit` of them. `limit` is from 1 to 200, and 50 if it's left out.

## GET /health

Answers `200` with `{"status": "ok"}` and the service's version. It needs no token.

## Running it

From this folder, `python3 -m ledger` runs the service with `ledger.ini`, on port 8080, with its database in `var/data/` and its logs in `var/log/`. `--port`, `--data-dir` and `--log-dir` override those. A file named `MAINTENANCE` in the data folder pauses writes while it's there.
