"""Source-backed as-of eligibility mechanics; no historical source is implied."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from numbers import Real
from typing import Literal

from portfolio_lab.data.calendar import trading_sessions

EventKind = Literal["listed", "member", "symbol", "tradable", "exit"]
KINDS = ("listed", "member", "symbol", "tradable", "exit")


@dataclass(frozen=True)
class EligibilityEvent:
    """An assertion effective at a session close and available by another close.

    Stable asset IDs identify individual securities, never mutable ticker names.
    ``known_at_session`` is when the evidence was actually available to research,
    not the retrieval date of a modern historical download. Future announcements
    may be known before they become effective; late records cannot rewrite past
    decisions. Source references must identify retained, inspectable evidence.
    """

    asset_id: str
    kind: EventKind
    effective_session: date
    known_at_session: date
    value: bool | str
    source_ref: str


@dataclass(frozen=True)
class AssetEligibility:
    asset_id: str
    symbol: str | None
    listed: bool | None
    member: bool | None
    tradable: bool | None
    exited: bool
    eligible: bool
    reasons: tuple[str, ...]
    evidence: tuple[EligibilityEvent, ...]


@dataclass(frozen=True)
class EligibilitySnapshot:
    decision_session: date
    execution_session: date | None
    audits: tuple[AssetEligibility, ...]

    @property
    def eligible_asset_ids(self) -> tuple[str, ...]:
        return tuple(audit.asset_id for audit in self.audits if audit.eligible)


class HeldAssetSafetyError(ValueError):
    """The available evidence cannot safely value or trade existing positions."""


def _text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a nonempty, trimmed string")


def _session(value: date, calendar: str) -> None:
    if type(value) is not date:
        raise ValueError("Session labels must be Python dates")
    sessions = trading_sessions(value, value + timedelta(days=1), calendar)
    if len(sessions) != 1 or sessions[0].date() != value:
        raise ValueError(f"{value} is not a {calendar} trading session")


def _state(asset_id: str, events: tuple[EligibilityEvent, ...]) -> AssetEligibility:
    state: dict[str, bool | str] = {}
    for event in events:
        state[event.kind] = event.value
    symbol = state.get("symbol")
    listed = state.get("listed")
    member = state.get("member")
    tradable = state.get("tradable")
    exited = state.get("exit", False) is True
    reasons: list[str] = []
    for kind in ("listed", "member", "tradable"):
        if kind not in state:
            reasons.append(f"{kind}_unknown")
        elif state[kind] is False:
            reasons.append(f"{kind}_false")
    if symbol is None:
        reasons.append("symbol_unknown")
    if exited:
        reasons.append("unsupported_exit")
    return AssetEligibility(
        asset_id=asset_id,
        symbol=symbol,
        listed=listed,
        member=member,
        tradable=tradable,
        exited=exited,
        eligible=not reasons,
        reasons=tuple(reasons),
        evidence=events,
    )


@dataclass(frozen=True)
class EligibilityLedger:
    """Immutable event history with deterministic stable-ID-ordered queries.

    Conflicting same-effective-session assertions and corrections are rejected.
    An exit is terminal for this security ID; a successor needs another ID. The
    caller supplies complete candidate discovery evidence separately: an event
    ledger cannot prove that missing securities never existed.
    """

    events: tuple[EligibilityEvent, ...]
    calendar: str = "XNYS"

    def __post_init__(self) -> None:
        if not isinstance(self.events, tuple):
            raise ValueError("Events must be an immutable tuple")
        _text(self.calendar, "Calendar")
        seen: set[tuple[str, str, date]] = set()
        sessions: set[date] = set()
        exits: dict[str, date] = {}
        for event in self.events:
            if not isinstance(event, EligibilityEvent):
                raise ValueError("Every record must be an EligibilityEvent")
            _text(event.asset_id, "Stable asset ID")
            _text(event.source_ref, "Source reference")
            if event.kind not in KINDS:
                raise ValueError(f"Unsupported event kind: {event.kind}")
            if event.kind == "symbol":
                _text(event.value, "Symbol")
            elif type(event.value) is not bool:
                raise ValueError(f"{event.kind} event values must be booleans")
            if event.kind == "exit":
                if event.value is not True or event.asset_id in exits:
                    raise ValueError("An exit must be true and unique for its asset")
                exits[event.asset_id] = event.effective_session
            for session in (event.effective_session, event.known_at_session):
                if type(session) is not date:
                    raise ValueError("Session labels must be Python dates")
                sessions.add(session)
            key = (event.asset_id, event.kind, event.effective_session)
            if key in seen:
                raise ValueError(f"Duplicate or conflicting event: {key}")
            seen.add(key)
        for session in sessions:
            _session(session, self.calendar)
        for event in self.events:
            exit_session = exits.get(event.asset_id)
            if exit_session is None or event.effective_session < exit_session:
                continue
            if event.kind in ("listed", "member", "tradable") and event.value:
                raise ValueError("A terminal asset cannot become active at/after exit")

    def query(
        self,
        decision_session: date,
        *,
        execution_session: date | None = None,
    ) -> EligibilitySnapshot:
        """Query information available at decision, optionally through execution.

        Execution screening uses only announcements known by the decision close.
        It cannot guarantee that no unexpected suspension happens afterwards.
        Unknown future asset identities are not disclosed in the earlier audit.
        """
        _session(decision_session, self.calendar)
        effective_limit = decision_session
        if execution_session is not None:
            _session(execution_session, self.calendar)
            if execution_session < decision_session:
                raise ValueError("Execution cannot precede decision")
            effective_limit = execution_session
        visible: dict[str, list[EligibilityEvent]] = {}
        for event in self.events:
            if event.known_at_session > decision_session:
                continue
            if event.asset_id not in visible:
                visible[event.asset_id] = []
            if event.effective_session <= effective_limit:
                visible[event.asset_id].append(event)
        audits: list[AssetEligibility] = []
        for asset_id in sorted(visible):
            ordered = tuple(
                sorted(
                    visible[asset_id],
                    key=lambda event: (event.effective_session, event.kind),
                )
            )
            audit = _state(asset_id, ordered)
            if execution_session is not None:
                decision_events = tuple(
                    event
                    for event in ordered
                    if event.effective_session <= decision_session
                )
                decision_audit = _state(asset_id, decision_events)
                reasons = list(decision_audit.reasons)
                for reason in audit.reasons:
                    if reason not in reasons:
                        reasons.append(reason)
                audit = AssetEligibility(
                    asset_id=audit.asset_id,
                    symbol=decision_audit.symbol,
                    listed=decision_audit.listed,
                    member=decision_audit.member,
                    tradable=decision_audit.tradable,
                    exited=decision_audit.exited,
                    eligible=not reasons,
                    reasons=tuple(reasons),
                    evidence=ordered,
                )
            audits.append(audit)
        return EligibilitySnapshot(decision_session, execution_session, tuple(audits))


def validate_held_assets(
    ledger: EligibilityLedger,
    holdings: Mapping[str, float],
    returns: Mapping[str, float],
    *,
    session: date,
    trading_asset_ids: Sequence[str] = (),
) -> None:
    """Block unsafe replay; never liquidate, fill returns or change positions.

    Holdings are nonnegative currency exposures entering the session; returns
    describe its ending interval. Suspended positions still require explicit
    valid returns, but cannot be traded. Membership removal permits normal later
    sale, while delisting/exit cannot grant a free liquidation. Version-1 replay
    rejects total-loss returns and has no terminal payout/corporate-action model.
    """
    snapshot = ledger.query(session)
    audits = {audit.asset_id: audit for audit in snapshot.audits}
    for asset_id, exposure in holdings.items():
        _text(asset_id, "Held stable asset ID")
        if isinstance(exposure, bool) or not isinstance(exposure, Real):
            raise HeldAssetSafetyError(f"{asset_id}: exposure must be real")
        if not isfinite(exposure) or exposure < 0:
            raise HeldAssetSafetyError(
                f"{asset_id}: exposure must be finite and nonnegative"
            )
        if exposure == 0:
            continue
        audit = audits.get(asset_id)
        if audit is None or audit.listed is None or audit.symbol is None:
            raise HeldAssetSafetyError(
                f"{asset_id}: held identity/listing evidence unavailable"
            )
        if audit.exited or audit.listed is False:
            raise HeldAssetSafetyError(f"{asset_id}: unsupported held exit/delisting")
        value = returns.get(asset_id)
        if (
            isinstance(value, bool)
            or not isinstance(value, Real)
            or not isfinite(value)
        ):
            raise HeldAssetSafetyError(
                f"{asset_id}: explicit finite held return required"
            )
        if value <= -1:
            raise HeldAssetSafetyError(
                f"{asset_id}: v1 requires returns greater than -1"
            )
    for asset_id in trading_asset_ids:
        _text(asset_id, "Traded stable asset ID")
        audit = audits.get(asset_id)
        if (
            audit is None
            or audit.listed is not True
            or audit.tradable is not True
            or audit.exited
        ):
            raise HeldAssetSafetyError(f"{asset_id}: trading unavailable at {session}")
