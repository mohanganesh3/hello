"""Amounts: from the decimal strings clients send to whole numbers of the currency's minor unit."""

from decimal import Decimal, InvalidOperation

# The ISO 4217 currencies the ledger takes, each with its number of decimal places.
CURRENCIES = {"CHF": 2, "EUR": 2, "GBP": 2, "JPY": 0, "SEK": 2, "USD": 2}


class AmountError(ValueError):
    """An amount the API refuses, with the reason it gives the client."""


def to_minor_units(amount, currency):
    """The amount as a whole number of the currency's minor unit, such as cents for EUR."""
    places = CURRENCIES[currency]
    if not isinstance(amount, str):
        raise AmountError('amount must be a string, such as "12.50"')
    try:
        value = Decimal(amount)
    except InvalidOperation:
        raise AmountError(f"amount {amount!r} isn't a decimal number") from None
    if not value.is_finite() or value <= 0:
        raise AmountError("amount must be a positive number")
    exponent = value.as_tuple().exponent
    if exponent < -places:
        raise AmountError(f"{currency} amounts have at most {places} decimal places")
    return int(value.scaleb(places))


def format_amount(minor, currency):
    """A whole number of minor units as the major-unit amount, such as 1250 EUR as 12.50."""
    places = CURRENCIES[currency]
    return f"{minor / 10**places:,.{places}f}"
