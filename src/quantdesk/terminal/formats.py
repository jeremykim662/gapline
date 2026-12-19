"""Small helpers that turn numbers into the text the screen prints."""

from decimal import ROUND_HALF_UP, Decimal

MINUS = "−"  # a real minus sign, which lines up better than a hyphen


def num(value: float, decimals: int = 2) -> str:
    """A number with thousands commas and a real minus sign, e.g. -5 -> '−5.00'."""
    text = f"{abs(value):,.{decimals}f}"
    if value < 0 and float(text.replace(",", "")) != 0:
        return MINUS + text
    return text


def signed(value: float, decimals: int = 2) -> str:
    """Like num(), but positive numbers get a plus sign, e.g. 0.12 -> '+0.12'."""
    text = num(value, decimals)
    if value > 0 and not text.startswith(MINUS) and float(text.replace(",", "")) != 0:
        return "+" + text
    return text


def bracketed(value: float, decimals: int = 2) -> str:
    """A number ready to drop into a formula: negatives get brackets, e.g. '(−0.085)'."""
    text = num(value, decimals)
    if text.startswith(MINUS):
        return f"({text})"
    return text


def money(value: float, decimals: int = 2) -> str:
    """Dollars, e.g. 500613 -> '$500,613.00' and -66 -> '−$66.00'."""
    text = num(value, decimals)
    if text.startswith(MINUS):
        return MINUS + "$" + text[1:]
    return "$" + text


def signed_money(value: float, decimals: int = 2) -> str:
    """Dollars with a plus sign on gains, e.g. 175 -> '+$175.00'."""
    text = money(value, decimals)
    if value > 0 and not text.startswith(MINUS) and text != money(0, decimals):
        return "+" + text
    return text


def shown(value, decimals: int) -> Decimal:
    """The number exactly as it is printed with this many decimals, kept as an exact decimal.

    Sums on the screen are worked out from these printed values, so a reader who
    checks a line with a calculator gets the same answer to the last digit shown.
    """
    if not isinstance(value, Decimal):
        value = Decimal(str(float(value)))
    step = Decimal(1).scaleb(-decimals)
    return value.quantize(step, rounding=ROUND_HALF_UP)


def distinct(first: float, second: float, decimals: int = 2, most: int = 8) -> tuple[str, str]:
    """Two numbers as text, with just enough decimals that different numbers look different.

    4.526 and 4.534 would both print as 4.53 with two decimals, and "4.53 < 4.53"
    reads like a mistake, so this prints 4.526 and 4.534 instead.
    """
    for places in range(decimals, most + 1):
        first_text = num(first, places)
        second_text = num(second, places)
        if first_text != second_text or first == second:
            break
    return first_text, second_text


def clear(value: float, decimals: int = 2, most: int = 10) -> str:
    """A number as text, with extra decimals if that is what it takes not to print it as zero."""
    for places in range(decimals, most + 1):
        text = num(value, places)
        if value == 0 or float(text.replace(",", "").replace(MINUS, "-")) != 0:
            break
    return text


def whole_or_cents(value: float) -> str:
    """Dollars with no decimals when it is a whole number of dollars, otherwise with cents."""
    if float(value) == int(value):
        return money(value, 0)
    return money(value, 2)
