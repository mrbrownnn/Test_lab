"""Layer 8 rewrite verification.

The model is allowed to rephrase the advice. It is not allowed to change what the
advice says. A model cannot be instructed into arithmetic honesty — it can only
be checked afterwards, and what the check looks at decides which lies get through.

The earlier check compared the SET of amounts in the rewrite against the set in
the report. Everything in this file is a rewrite that passes that check and
should not.
"""

from __future__ import annotations

from coach_core.reasoning.report import AdvisoryReport

PLAN = "Trả nợ 5.000.000đ, tiết kiệm 3.000.000đ"


def report() -> AdvisoryReport:
    return AdvisoryReport(next_actions=[PLAN])


class TestLabelledAmounts:
    def test_each_amount_is_paired_with_its_own_clause(self):
        assert report().labelled_amounts() == [
            ("trả nợ", "5.000.000đ"),
            ("tiết kiệm", "3.000.000đ"),
        ]

    def test_key_amounts_still_available_for_callers_that_want_them(self):
        assert report().key_amounts() == ["5.000.000đ", "3.000.000đ"]


class TestFaithfulRewritesAreAccepted:
    def test_reordered_wording_is_fine(self):
        # Vietnamese puts the label after the amount as often as before it.
        # Rejecting this would reject nearly every good rewrite.
        assert (
            report().verify_rewrite("Hãy dành 5.000.000đ để trả nợ, và tiết kiệm 3.000.000đ nhé")
            == []
        )

    def test_added_prose_is_fine(self):
        assert (
            report().verify_rewrite(
                "Mình gợi ý thế này: mỗi tháng trả nợ 5.000.000đ. "
                "Phần còn lại, tiết kiệm 3.000.000đ."
            )
            == []
        )


class TestUnfaithfulRewritesAreRejected:
    def test_swapped_amounts_are_caught(self):
        # THE case. Same two numbers, both present, advice reversed.
        problems = report().verify_rewrite("Bạn nên trả nợ 3.000.000đ, tiết kiệm 5.000.000đ")
        assert any(p.startswith("amount_relabelled") for p in problems)

    def test_invented_amount_is_caught(self):
        problems = report().verify_rewrite(
            "Trả nợ 5.000.000đ, tiết kiệm 3.000.000đ, lãi suất 1.200.000đ"
        )
        assert "amount_invented:1.200.000đ" in problems

    def test_dropped_amount_is_caught(self):
        problems = report().verify_rewrite("Bạn nên trả nợ 5.000.000đ")
        assert "amount_missing:3.000.000đ" in problems

    def test_negated_recommendation_is_caught(self):
        rep = AdvisoryReport(next_actions=["Bạn nên trả nợ trước 5.000.000đ"])
        problems = rep.verify_rewrite("Bạn nên xem lại, nhưng chưa nên trả nợ trước 5.000.000đ")
        assert any(p.startswith("possible_negation") for p in problems)

    def test_empty_rewrite_is_rejected(self):
        assert report().verify_rewrite("") == ["empty"]


class TestAllocationAmounts:
    def test_allocation_rows_are_labelled_by_bucket(self):
        rep = AdvisoryReport()
        pairs = rep.labelled_amounts()
        assert pairs == [], "no allocation means no allocation pairs"
