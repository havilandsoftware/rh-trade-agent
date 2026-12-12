"""Per-symbol position cap (RH-2532)."""
from rh_math.utils import cap_position_value


def test_buy_under_cap_is_unchanged():
    assert cap_position_value(10_000, 0, 500) == 500


def test_buy_is_trimmed_to_remaining_room():
    # cap 10% of 10k = 1000; already hold 800 -> only 200 more
    assert cap_position_value(10_000, 800, 500) == 200


def test_already_over_cap_buys_nothing():
    assert cap_position_value(10_000, 1_500, 500) == 0.0


def test_custom_cap_and_bad_inputs():
    assert cap_position_value(10_000, 0, 5_000, max_symbol_pct=0.25) == 2_500
    assert cap_position_value(0, 0, 500) == 0.0
    assert cap_position_value(10_000, 0, -5) == 0.0
