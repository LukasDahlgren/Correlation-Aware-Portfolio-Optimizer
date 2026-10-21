"""Invented event histories establish mechanics, not historical source coverage."""

from datetime import date

import pytest

from portfolio_lab.research.eligibility import (
    EligibilityEvent,
    EligibilityLedger,
    HeldAssetSafetyError,
    validate_held_assets,
)

START = date(2024, 1, 2)
DECISION = date(2024, 1, 3)
EXECUTION = date(2024, 1, 4)
LATER = date(2024, 1, 5)


def event(kind, value, effective=START, known=START, asset_id="security-1"):
    return EligibilityEvent(
        asset_id, kind, effective, known, value, "fixture:events-v1"
    )


def active(asset_id="security-1"):
    return (
        event("listed", True, asset_id=asset_id),
        event("member", True, asset_id=asset_id),
        event("symbol", "OLD", asset_id=asset_id),
        event("tradable", True, asset_id=asset_id),
    )


def test_listing_requires_all_explicit_evidence():
    ledger = EligibilityLedger((event("listed", True),))
    snapshot = ledger.query(DECISION)
    assert snapshot.eligible_asset_ids == ()
    assert snapshot.audits[0].reasons == (
        "member_unknown",
        "tradable_unknown",
        "symbol_unknown",
    )


def test_new_listing_does_not_exist_before_known_date():
    future = tuple(
        event(kind, value, LATER, LATER, "new-security")
        for kind, value in (
            ("listed", True),
            ("member", True),
            ("symbol", "IPO"),
            ("tradable", True),
        )
    )
    ledger = EligibilityLedger(active() + future)
    assert ledger.query(DECISION).eligible_asset_ids == ("security-1",)
    assert len(ledger.query(DECISION).audits) == 1
    assert ledger.query(LATER).eligible_asset_ids == ("new-security", "security-1")


def test_announced_ipo_cannot_qualify_before_its_listing():
    events = tuple(
        event(kind, value, EXECUTION, START)
        for kind, value in (
            ("listed", True),
            ("member", True),
            ("symbol", "IPO"),
            ("tradable", True),
        )
    )
    ledger = EligibilityLedger(events)
    assert not ledger.query(DECISION, execution_session=EXECUTION).eligible_asset_ids
    assert ledger.query(EXECUTION).eligible_asset_ids == ("security-1",)


def test_rename_preserves_security_id_and_prior_symbol():
    rename = event("symbol", "NEW", EXECUTION, DECISION)
    ledger = EligibilityLedger(active() + (rename,))
    assert ledger.query(DECISION).audits[0].symbol == "OLD"
    renamed = ledger.query(EXECUTION)
    assert renamed.eligible_asset_ids == ("security-1",)
    assert renamed.audits[0].symbol == "NEW"
    assert rename in renamed.audits[0].evidence


def test_late_learned_record_does_not_rewrite_earlier_decision():
    suspension = event("tradable", False, DECISION, LATER)
    earlier = EligibilityLedger(active()).query(DECISION)
    ledger = EligibilityLedger(active() + (suspension,))
    assert ledger.query(DECISION) == earlier
    assert ledger.query(DECISION, execution_session=EXECUTION).eligible_asset_ids
    assert not ledger.query(LATER).eligible_asset_ids


def test_announced_suspension_blocks_execution_without_lookahead():
    suspension = event("tradable", False, EXECUTION, DECISION)
    ledger = EligibilityLedger(active() + (suspension,))
    assert ledger.query(DECISION).eligible_asset_ids
    audit = ledger.query(DECISION, execution_session=EXECUTION).audits[0]
    assert audit.reasons == ("tradable_false",)
    assert suspension in audit.evidence


def test_membership_removal_excludes_selection_but_preserves_held_accounting():
    ledger = EligibilityLedger(active() + (event("member", False, DECISION),))
    assert ledger.query(DECISION).audits[0].reasons == ("member_false",)
    validate_held_assets(
        ledger,
        {"security-1": 100.0},
        {"security-1": 0.02},
        session=DECISION,
        trading_asset_ids=("security-1",),
    )


def test_suspension_requires_valuation_and_prevents_trading():
    ledger = EligibilityLedger(active() + (event("tradable", False, DECISION),))
    validate_held_assets(
        ledger, {"security-1": 100}, {"security-1": -0.1}, session=DECISION
    )
    with pytest.raises(HeldAssetSafetyError, match="trading unavailable"):
        validate_held_assets(
            ledger,
            {"security-1": 100},
            {"security-1": -0.1},
            session=DECISION,
            trading_asset_ids=("security-1",),
        )


def test_missing_held_return_blocks_instead_of_filling_or_selling():
    ledger = EligibilityLedger(active())
    holdings = {"security-1": 100.0}
    with pytest.raises(HeldAssetSafetyError, match="finite held return"):
        validate_held_assets(ledger, holdings, {}, session=DECISION)
    assert holdings == {"security-1": 100.0}


def test_exit_blocks_even_with_a_plausible_available_return():
    ledger = EligibilityLedger(active() + (event("exit", True, DECISION),))
    assert ledger.query(DECISION).audits[0].reasons == ("unsupported_exit",)
    with pytest.raises(HeldAssetSafetyError, match="unsupported held exit"):
        validate_held_assets(
            ledger, {"security-1": 100}, {"security-1": -0.2}, session=DECISION
        )


def test_delisting_without_terminal_model_blocks_held_security():
    ledger = EligibilityLedger(active() + (event("listed", False, DECISION),))
    with pytest.raises(HeldAssetSafetyError, match="exit/delisting"):
        validate_held_assets(
            ledger, {"security-1": 100}, {"security-1": 0.0}, session=DECISION
        )


def test_total_loss_requires_a_new_accounting_contract():
    ledger = EligibilityLedger(active())
    with pytest.raises(HeldAssetSafetyError, match="greater than -1"):
        validate_held_assets(
            ledger, {"security-1": 100}, {"security-1": -1.0}, session=DECISION
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "0.01"])
def test_invalid_held_return_is_rejected(value):
    with pytest.raises(HeldAssetSafetyError, match="finite held return"):
        validate_held_assets(
            EligibilityLedger(active()),
            {"security-1": 100},
            {"security-1": value},
            session=DECISION,
        )


def test_unknown_held_security_is_not_silently_dropped():
    with pytest.raises(HeldAssetSafetyError, match="evidence unavailable"):
        validate_held_assets(
            EligibilityLedger(active()),
            {"missing": 100},
            {"missing": 0.1},
            session=DECISION,
        )


@pytest.mark.parametrize("exposure", [-1, float("nan"), True, "100"])
def test_invalid_exposure_is_rejected(exposure):
    with pytest.raises(HeldAssetSafetyError, match="exposure"):
        validate_held_assets(
            EligibilityLedger(active()),
            {"security-1": exposure},
            {"security-1": 0.1},
            session=DECISION,
        )


def test_zero_unheld_position_needs_no_return():
    validate_held_assets(EligibilityLedger(()), {"old": 0.0}, {}, session=DECISION)


def test_duplicate_same_effective_event_is_ambiguous_even_if_learned_later():
    with pytest.raises(ValueError, match="conflicting"):
        EligibilityLedger(active() + (event("symbol", "CORRECTED", START, LATER),))


def test_security_id_cannot_restart_after_terminal_exit():
    with pytest.raises(ValueError, match="terminal asset"):
        EligibilityLedger(
            active() + (event("exit", True, DECISION), event("listed", True, LATER))
        )


def test_unknown_event_kind_is_rejected():
    with pytest.raises(ValueError, match="Unsupported event"):
        EligibilityLedger((event("unknown", True),))


def test_source_reference_is_mandatory():
    record = EligibilityEvent("a", "listed", START, START, True, " ")
    with pytest.raises(ValueError, match="Source reference"):
        EligibilityLedger((record,))


def test_non_session_event_is_rejected():
    with pytest.raises(ValueError, match="no trading sessions"):
        EligibilityLedger((event("listed", True, date(2024, 1, 6)),))


def test_boolean_state_cannot_be_inferred_from_text():
    with pytest.raises(ValueError, match="booleans"):
        EligibilityLedger((event("listed", "true"),))


def test_deterministic_order_is_independent_of_input_order():
    records = active("b") + active("a")
    first = EligibilityLedger(records).query(DECISION)
    second = EligibilityLedger(tuple(reversed(records))).query(DECISION)
    assert first == second
    assert first.eligible_asset_ids == ("a", "b")


def test_execution_before_decision_is_rejected():
    with pytest.raises(ValueError, match="precede"):
        EligibilityLedger(active()).query(DECISION, execution_session=START)
