"""Cross-checking model-extracted amounts against what the user wrote.

These are the regression tests for the gap described in
docs/adr/0003-determinism-is-not-correctness.md: the reasoning layer is
deterministic, but every number entering it came from a language model, and a
magnitude slip produces advice that is wrong, self-consistent, and indisting-
uishable from advice that is right.

Not one test here calls a model.
"""

from __future__ import annotations

import pytest
from coach_core.agent import crosscheck as cc
from coach_core.agent.money import parse_all_money


class TestParseAllMoney:
    def test_finds_every_amount_in_order(self):
        assert parse_all_money("lương 10 triệu, nhà 2,4 triệu, nợ 500 nghìn") == [
            10_000_000.0,
            2_400_000.0,
            500_000.0,
        ]

    def test_bare_number_without_a_unit_is_not_an_amount(self):
        # "8000" could be dong, thousands, or a reference number. Guessing here
        # would corrupt more than it repairs.
        assert parse_all_money("thu nhập 8000") == []

    def test_empty_input(self):
        assert parse_all_money("") == []


class TestCheckExtracted:
    def test_dropped_magnitude_word_is_corrected(self):
        values, result = cc.check_extracted({"monthly_income": 10}, "lương 10 triệu")
        assert values["monthly_income"] == 10_000_000.0
        assert result.discrepancies[0].severity == "corrected"

    def test_correct_value_is_left_alone(self):
        values, result = cc.check_extracted({"monthly_income": 10_000_000}, "lương 10 triệu")
        assert values["monthly_income"] == 10_000_000
        assert result.ok

    def test_usd_conversion_is_caught(self):
        # The model silently converting to dollars is the same class of failure
        # as dropping the magnitude word, and just as invisible downstream.
        values, _ = cc.check_extracted({"monthly_income": 400}, "lương 10 triệu")
        assert values["monthly_income"] == 10_000_000.0

    def test_no_unit_in_sentence_means_no_correction(self):
        values, result = cc.check_extracted({"monthly_income": 8_000_000}, "thu nhập 8000000")
        assert values["monthly_income"] == 8_000_000
        assert result.ok

    def test_none_passes_through(self):
        values, result = cc.check_extracted({"monthly_income": None}, "lương 10 triệu")
        assert values["monthly_income"] is None
        assert result.ok

    def test_rounding_is_not_a_mismatch(self):
        # The threshold is deliberately wide. Arguing with the model about
        # 2.4 vs 2.4 million is not what this is for.
        values, result = cc.check_extracted({"savings_goal": 2_400_000}, "để dành 2,4 triệu")
        assert result.ok
        assert values["savings_goal"] == 2_400_000


class TestCheckItemised:
    SENTENCE = "nợ thẻ 50 triệu, vay mua xe 300 triệu"

    def test_each_item_matches_its_own_amount(self):
        # The bug this pins: comparing every item against the FIRST amount in the
        # sentence rewrites the 300-million car loan as 50 million.
        items, result = cc.check_itemised(
            [{"name": "the", "amount": 50}, {"name": "xe", "amount": 300}],
            "amount",
            self.SENTENCE,
            prefix="debts",
        )
        assert [i["amount"] for i in items] == [50_000_000.0, 300_000_000.0]
        assert len(result.discrepancies) == 2

    def test_partial_extraction_uses_scale_matching(self):
        # Only one item extracted from a two-amount sentence: positional matching
        # does not apply, so the scale heuristic has to pick 300 triệu, not the
        # numerically-closer 50 triệu.
        items, _ = cc.check_itemised(
            [{"name": "xe", "amount": 300}], "amount", self.SENTENCE, prefix="debts"
        )
        assert items[0]["amount"] == 300_000_000.0

    def test_already_correct_items_are_untouched(self):
        items, result = cc.check_itemised(
            [{"name": "xe", "amount": 300_000_000}],
            "amount",
            "vay mua xe 300 triệu",
            prefix="debts",
        )
        assert result.ok
        assert items[0]["amount"] == 300_000_000

    def test_no_amounts_in_sentence_is_a_no_op(self):
        items, result = cc.check_itemised(
            [{"name": "xe", "amount": 300}],
            "amount",
            "tôi có một khoản vay",
            prefix="debts",
        )
        assert result.ok
        assert items[0]["amount"] == 300

    def test_empty_and_none_are_survivable(self):
        assert cc.check_itemised(None, "amount", "x", prefix="d")[0] == []
        assert cc.check_itemised([], "amount", "x", prefix="d")[0] == []

    def test_input_is_not_mutated(self):
        original = [{"name": "xe", "amount": 300}]
        cc.check_itemised(original, "amount", self.SENTENCE, prefix="debts")
        assert original[0]["amount"] == 300, "caller's dict was mutated in place"


class TestCheckAnalystAmounts:
    def test_figure_wildly_beyond_anything_known_is_flagged(self):
        result = cc.check_analyst_amounts(
            {"monthly_payment": 900_000_000_000},
            source_texts=["lương 10 triệu"],
        )
        assert result.flagged
        assert result.flagged[0].severity == "flagged", (
            "analyst values must never be silently overwritten"
        )

    def test_derived_figure_within_scale_is_accepted(self):
        # Analysts legitimately compute numbers that appear nowhere in the input.
        result = cc.check_analyst_amounts(
            {"monthly_payment": 3_000_000}, source_texts=["lương 10 triệu"]
        )
        assert result.ok

    def test_stored_profile_amounts_count_as_known(self):
        # Regression: profile values are numbers, not text. Routing them through
        # the text parser contributes nothing, because a bare 500000000 has no
        # magnitude word — so the ceiling collapses to the message alone.
        result = cc.check_analyst_amounts(
            {"monthly_payment": 400_000_000},
            source_texts=["mình muốn trả nợ"],
            known_amounts=[500_000_000],
        )
        assert result.ok

    def test_no_known_amounts_means_nothing_to_check_against(self):
        result = cc.check_analyst_amounts({"amount": 1}, source_texts=[""])
        assert result.ok

    def test_non_money_fields_are_ignored(self):
        # A 12-month horizon is not an implausible amount. Flagging it would
        # train everyone to ignore this check.
        result = cc.check_analyst_amounts(
            {"months": 12, "interest_rate": 18.5}, source_texts=["lương 10 triệu"]
        )
        assert result.ok

    def test_nested_amounts_are_reached(self):
        result = cc.check_analyst_amounts(
            {"plan": {"steps": [{"amount": 900_000_000_000}]}},
            source_texts=["lương 10 triệu"],
        )
        assert result.flagged


class TestLogFields:
    def test_log_fields_carry_codes_not_values(self):
        _, result = cc.check_extracted({"monthly_income": 10}, "lương 10 triệu")
        rendered = str(result.as_log_fields())
        assert "10000000" not in rendered, "an amount reached the log fields"
        assert "monthly_income" in rendered


@pytest.mark.parametrize(
    ("model_value", "text_value", "expected"),
    [
        (10, 10_000_000, True),  # magnitude dropped
        (10_000_000, 10_000_000, False),
        (2_400_000, 2_500_000, False),  # rounding, not a slip
        (0, 0, False),
        (0, 5_000_000, True),
    ],
)
def test_mismatch_threshold(model_value, text_value, expected):
    assert cc._mismatched(model_value, text_value, 100.0) is expected
