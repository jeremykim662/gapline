"""Tests for the helpers that turn numbers into the text on the screen."""

from decimal import Decimal

from quantdesk.terminal.formats import (
    MINUS, bracketed, clear, distinct, money, num, shown, signed, signed_money, whole_or_cents,
)


def test_num_adds_commas_and_a_real_minus_sign():
    assert num(25031.25) == "25,031.25"
    assert num(-5) == MINUS + "5.00"
    assert num(1.306, 3) == "1.306"


def test_a_tiny_negative_number_does_not_print_as_minus_zero():
    assert num(-0.001) == "0.00"
    assert signed(-0.001) == "0.00"
    assert signed(0.001) == "0.00"


def test_signed_puts_a_plus_on_gains():
    assert signed(0.12) == "+0.12"
    assert signed(-0.12) == MINUS + "0.12"


def test_bracketed_wraps_negative_numbers_for_formulas():
    assert bracketed(-0.085, 3) == "(" + MINUS + "0.085)"
    assert bracketed(1.3, 1) == "1.3"


def test_money_puts_the_minus_before_the_dollar_sign():
    assert money(500613, 0) == "$500,613"
    assert money(-66) == MINUS + "$66.00"
    assert signed_money(175) == "+$175.00"
    assert signed_money(-66) == MINUS + "$66.00"
    assert signed_money(0) == "$0.00"


def test_distinct_adds_decimals_until_two_different_numbers_look_different():
    assert distinct(4.526, 4.534) == ("4.526", "4.534")
    assert distinct(1.26, 4.53) == ("1.26", "4.53")
    assert distinct(4.45, 4.45) == ("4.45", "4.45")  # really equal, so they stay equal


def test_clear_never_prints_a_number_that_is_not_zero_as_zero():
    assert clear(0.00004, 4) == "0.00004"
    assert clear(-0.0000003, 4) == MINUS + "0.0000003"
    assert clear(-0.0075, 4) == MINUS + "0.0075"
    assert clear(0.0, 4) == "0.0000"


def test_shown_is_the_number_exactly_as_printed():
    assert shown(1.29501234, 4) == Decimal("1.2950")
    assert shown(-5.00005, 4) == Decimal("-5.0001")
    assert num(shown(8.2291, 4), 4) == "8.2291"


def test_whole_or_cents_keeps_half_dollars_visible():
    assert whole_or_cents(517055.0) == "$517,055"
    assert whole_or_cents(354062.5) == "$354,062.50"
