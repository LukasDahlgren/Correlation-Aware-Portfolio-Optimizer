"""Immutable procedure records and explicit, single-claim holdout safeguards.

These controls catch accidental configuration/code drift and repeated openings.
They cannot prove that a person has never inspected a dataset. No function here
downloads observations, opens market data or runs a reserved evaluation.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from portfolio_lab.data.calendar import trading_sessions
from portfolio_lab.lifecycle import (
    BANKRUPTCY_POLICY,
    LifecycleBundle,
    load_lifecycle_bundle,
)
from portfolio_lab.replay import _inside
from portfolio_lab.run_bundle import (
    RunBundle,
    _checksum,
    _fields,
    _number,
    _read_json,
    _text,
    _validate_records,
    load_run_bundle,
)

COMPARISON_METHODS = {
    "equal_weight": "equal_weight_eligible_v1",
    "full_min_variance": "full_eligible_ledoit_wolf_min_variance_v1",
}

METRICS = (
    "net_growth",
    "annualized_growth",
    "annualized_volatility",
    "max_drawdown",
    "fees",
    "gross_turnover",
    "max_realized_weight",
    "max_issuer_weight",
    "mean_hhi",
    "min_effective_assets",
)


def _session(value: date, calendar: str) -> None:
    if type(value) is not date:
        raise ValueError("Evaluation boundaries must be Python dates")
    sessions = trading_sessions(value, value + timedelta(days=1), calendar)
    if sessions[0].date() != value:
        raise ValueError(f"{value} is not a {calendar} session")


@dataclass(frozen=True)
class EvaluationSpec:
    """Choices that must be explicit before opening a final evaluation period."""

    asset_ids: tuple[str, ...]
    selection_method: str
    subset_size: int
    candidate_score_budget: int
    max_weight: float
    initial_capital: float
    cost_bps_per_side: tuple[float, ...]
    development_last_session: date
    holdout_first_session: date
    holdout_last_session: date
    primary_metrics: tuple[str, ...]
    universe_policy: str
    synthetic_data: bool
    calendar: str = "XNYS"
    training_observations: int = 252
    comparison_strategies: tuple[str, ...] = ("subset",)
    accounting_contract: str = "complete_panel_v1"
    history_policy: str = "complete_panel_252_v1"

    def __post_init__(self) -> None:
        policies = (self.accounting_contract, self.history_policy)
        if policies not in (
            ("complete_panel_v1", "complete_panel_252_v1"),
            ("lifecycle_v2", "ordinary_252_session_close_v1"),
        ):
            raise ValueError(
                "Accounting contract and history policy must be a supported pair"
            )
        strategies = self.comparison_strategies
        if not isinstance(strategies, tuple) or not strategies:
            raise ValueError("Comparison strategies must be a nonempty immutable tuple")
        for strategy in strategies:
            if type(strategy) is not str or strategy not in (
                "subset",
                *COMPARISON_METHODS,
            ):
                raise ValueError("Unsupported comparison strategy")
        if strategies[0] != "subset" or len(set(strategies)) != len(strategies):
            raise ValueError("Comparison strategies must be unique with subset first")
        _text(self.calendar, "calendar")
        if not isinstance(self.asset_ids, tuple) or not self.asset_ids:
            raise ValueError("asset_ids must be a nonempty immutable tuple")
        for asset in self.asset_ids:
            _text(asset, "asset ID")
            if asset == "session" or any(ord(character) < 32 for character in asset):
                raise ValueError("Invalid stable asset ID")
        if len(set(self.asset_ids)) != len(self.asset_ids):
            raise ValueError("Duplicate stable asset ID")
        _text(self.selection_method, "selection method")
        _text(self.universe_policy, "universe policy")
        if type(self.subset_size) is not int or not 1 <= self.subset_size <= len(
            self.asset_ids
        ):
            raise ValueError("Invalid frozen subset size")
        if (
            type(self.candidate_score_budget) is not int
            or self.candidate_score_budget < 1
        ):
            raise ValueError("Invalid frozen candidate-score budget")
        required_scores = 0
        for step in range(self.subset_size):
            required_scores += len(self.asset_ids) - step
        if self.candidate_score_budget < required_scores:
            raise ValueError(
                "Frozen budget cannot cover the declared candidate universe"
            )
        cap = _number(self.max_weight, "max_weight")
        if not 0 < cap <= 1 or self.subset_size * cap < 1:
            raise ValueError("Frozen weight cap is infeasible for the subset")
        if _number(self.initial_capital, "initial_capital") <= 0:
            raise ValueError("Frozen capital must be positive")
        if not isinstance(self.cost_bps_per_side, tuple) or not self.cost_bps_per_side:
            raise ValueError("Frozen costs must be a nonempty tuple")
        for cost in self.cost_bps_per_side:
            if not 0 <= _number(cost, "cost_bps_per_side") < 10000:
                raise ValueError("Invalid frozen cost")
        if len(set(self.cost_bps_per_side)) != len(self.cost_bps_per_side):
            raise ValueError("Duplicate frozen cost configuration")
        if type(self.synthetic_data) is not bool:
            raise ValueError("synthetic_data must be boolean")
        if (
            type(self.training_observations) is not int
            or self.training_observations != 252
        ):
            raise ValueError("Frozen selection requires 252 training returns")
        if not isinstance(self.primary_metrics, tuple) or not self.primary_metrics:
            raise ValueError("Declare primary metrics before evaluation")
        if len(set(self.primary_metrics)) != len(self.primary_metrics):
            raise ValueError("Duplicate primary metric")
        for metric in self.primary_metrics:
            if metric not in METRICS:
                raise ValueError(f"Unsupported primary metric: {metric}")
        for session in (
            self.development_last_session,
            self.holdout_first_session,
            self.holdout_last_session,
        ):
            _session(session, self.calendar)
        if (
            not self.development_last_session
            < self.holdout_first_session
            <= self.holdout_last_session
        ):
            raise ValueError(
                "Development and final holdout must be chronological and disjoint"
            )


@dataclass(frozen=True)
class FrozenEvaluation:
    directory: Path
    specification: EvaluationSpec
    fingerprint: str
    artifacts: dict[str, dict[str, str]]


def _json(value: dict) -> bytes:
    return (
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _spec_record(spec: EvaluationSpec) -> dict:
    record = dict(vars(spec))
    if spec.accounting_contract == "complete_panel_v1":
        record.pop("accounting_contract")
        record.pop("history_policy")
    if (
        spec.comparison_strategies == ("subset",)
        and spec.accounting_contract == "complete_panel_v1"
    ):
        # Preserve the original version-1 specification bytes and fingerprints.
        record.pop("comparison_strategies")
    else:
        record["comparison_strategies"] = list(spec.comparison_strategies)
    for field in (
        "development_last_session",
        "holdout_first_session",
        "holdout_last_session",
    ):
        record[field] = str(record[field])
    for field in ("asset_ids", "cost_bps_per_side", "primary_metrics"):
        record[field] = list(record[field])
    return record


def _restore_spec(record: dict, *, schema_version: int) -> EvaluationSpec:
    expected = set(EvaluationSpec.__dataclass_fields__)
    if schema_version in (1, 2):
        expected.remove("accounting_contract")
        expected.remove("history_policy")
    if schema_version == 1:
        expected.remove("comparison_strategies")
    _fields(record, expected, "Frozen specification")
    fields = dict(record)
    if schema_version in (2, 3):
        strategies = fields["comparison_strategies"]
        if not isinstance(strategies, list):
            raise ValueError("Frozen comparison_strategies must be an array")
        fields["comparison_strategies"] = tuple(strategies)
    for field in (
        "development_last_session",
        "holdout_first_session",
        "holdout_last_session",
    ):
        value = fields[field]
        parsed = date.fromisoformat(value)
        if str(parsed) != value:
            raise ValueError("Frozen dates must be exact ISO labels")
        fields[field] = parsed
    for field in ("asset_ids", "cost_bps_per_side", "primary_metrics"):
        if not isinstance(fields[field], list):
            raise ValueError(f"Frozen {field} must be an array")
        fields[field] = tuple(fields[field])
    spec = EvaluationSpec(**fields)
    if schema_version == 3 and spec.accounting_contract != "lifecycle_v2":
        raise ValueError(
            "Schema-3 freeze requires the lifecycle accounting/history pair"
        )
    return spec


def _freeze_schema(specification: EvaluationSpec) -> int:
    if specification.accounting_contract == "lifecycle_v2":
        return 3
    return 1 if specification.comparison_strategies == ("subset",) else 2


def freeze_evaluation(
    output: Path, *, specification: EvaluationSpec, artifacts: dict[str, Path]
) -> FrozenEvaluation:
    """Snapshot explicitly declared code/config/development artifacts without overwrite.

    Include all code, build/lockfiles and eligibility/data-policy evidence that
    define the procedure. The caller owns inventory completeness. Reserved
    observation files must not be included merely to calculate a freeze hash.
    """
    if not isinstance(specification, EvaluationSpec):
        raise ValueError("Expected a validated EvaluationSpec")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("Freeze must identify retained procedure artifacts")
    source_bytes = {}
    for label, path in artifacts.items():
        _text(label, "artifact label")
        source_bytes[label] = path.read_bytes()
    output.mkdir(parents=True, exist_ok=False)
    (output / "artifacts").mkdir()
    records = {}
    for index, label in enumerate(sorted(source_bytes)):
        relative = f"artifacts/{index:05d}.bin"
        contents = source_bytes[label]
        (output / relative).write_bytes(contents)
        records[label] = {
            "snapshot": relative,
            "sha256": _digest(contents),
            "source_path": str(artifacts[label].resolve()),
        }
    manifest = {
        "schema_version": _freeze_schema(specification),
        "kind": "frozen-evaluation-procedure",
        "declared_at_utc": datetime.now(UTC).isoformat(),
        "specification": _spec_record(specification),
        "artifacts": records,
    }
    manifest["fingerprint"] = _digest(_json(manifest))
    (output / "manifest.json").write_bytes(_json(manifest))
    return load_frozen_evaluation(output)


def load_frozen_evaluation(
    directory: Path, *, verify_current_artifacts: bool = False
) -> FrozenEvaluation:
    """Verify saved bytes; optionally reject drift in their live source files."""
    manifest = _read_json((directory / "manifest.json").read_bytes())
    _fields(
        manifest,
        {
            "schema_version",
            "kind",
            "declared_at_utc",
            "specification",
            "artifacts",
            "fingerprint",
        },
        "Frozen evaluation",
    )
    if (
        type(manifest["schema_version"]) is not int
        or manifest["schema_version"] not in (1, 2, 3)
        or manifest["kind"] != "frozen-evaluation-procedure"
    ):
        raise ValueError("Unsupported frozen evaluation schema")
    fingerprint = manifest.pop("fingerprint")
    _checksum(fingerprint, "frozen evaluation fingerprint")
    if _digest(_json(manifest)) != fingerprint:
        raise ValueError("Frozen evaluation configuration checksum mismatch")
    declared = datetime.fromisoformat(manifest["declared_at_utc"])
    if declared.tzinfo is None or declared.utcoffset() != timedelta(0):
        raise ValueError("Freeze declaration must have a UTC timestamp")
    spec = _restore_spec(
        manifest["specification"], schema_version=manifest["schema_version"]
    )
    records = manifest["artifacts"]
    if not isinstance(records, dict) or not records:
        raise ValueError("Missing frozen artifacts")
    for index, (label, record) in enumerate(sorted(records.items())):
        _text(label, "artifact label")
        _fields(record, {"snapshot", "sha256", "source_path"}, "Frozen artifact")
        if record["snapshot"] != f"artifacts/{index:05d}.bin":
            raise ValueError("Invalid frozen snapshot path")
        path = directory / record["snapshot"]
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Frozen artifact path escapes snapshot")
        _checksum(record["sha256"], "frozen artifact checksum")
        if _digest(path.read_bytes()) != record["sha256"]:
            raise ValueError(f"Frozen artifact checksum mismatch: {label}")
        _text(record["source_path"], "artifact source path")
        if (
            verify_current_artifacts
            and _digest(Path(record["source_path"]).read_bytes()) != record["sha256"]
        ):
            raise ValueError(f"Procedure artifact changed after freeze: {label}")
    return FrozenEvaluation(directory, spec, fingerprint, records)


def guard_development_range(
    frozen: FrozenEvaluation, *, first_session: date, last_session: date
) -> None:
    """Check requested boundaries before opening or processing observations."""
    spec = frozen.specification
    _session(first_session, spec.calendar)
    _session(last_session, spec.calendar)
    if first_session > last_session or last_session > spec.development_last_session:
        raise ValueError("Development range exceeds the frozen development boundary")


def claim_holdout(directory: Path) -> Path:
    """Record a single whole-period opening before a caller reads holdout data.

    Atomic directory creation prevents repeated or parallel claims in this frozen
    procedure. Failed/interrupted claims remain consumed; no silent retry or reset.
    This function only writes the claim; it never reads reserved observations.
    """
    frozen = load_frozen_evaluation(directory, verify_current_artifacts=True)
    claim = directory / "holdout-claim"
    claim.mkdir(exist_ok=False)
    spec = frozen.specification
    record = {
        "schema_version": 1,
        "kind": "whole-holdout-claim",
        "frozen_evaluation_sha256": frozen.fingerprint,
        "claimed_at_utc": datetime.now(UTC).isoformat(),
        "first_session": str(spec.holdout_first_session),
        "last_session": str(spec.holdout_last_session),
    }
    (claim / "claim.json").write_bytes(_json(record))
    return claim


def _verify_claim(frozen: FrozenEvaluation) -> None:
    claim = _read_json((frozen.directory / "holdout-claim/claim.json").read_bytes())
    _fields(
        claim,
        {
            "schema_version",
            "kind",
            "frozen_evaluation_sha256",
            "claimed_at_utc",
            "first_session",
            "last_session",
        },
        "Holdout claim",
    )
    if (
        type(claim["schema_version"]) is not int
        or claim["schema_version"] != 1
        or claim["kind"] != "whole-holdout-claim"
        or claim["frozen_evaluation_sha256"] != frozen.fingerprint
        or claim["first_session"] != str(frozen.specification.holdout_first_session)
        or claim["last_session"] != str(frozen.specification.holdout_last_session)
    ):
        raise ValueError("Holdout claim differs from the frozen procedure")
    claimed = datetime.fromisoformat(claim["claimed_at_utc"])
    if claimed.tzinfo is None or claimed.utcoffset() != timedelta(0):
        raise ValueError("Claim must have a UTC timestamp")
    manifest = _read_json((frozen.directory / "manifest.json").read_bytes())
    if claimed < datetime.fromisoformat(manifest["declared_at_utc"]):
        raise ValueError("Holdout claim predates the procedure freeze")


def validate_frozen_bundle(directory: Path, bundle_path: Path) -> RunBundle:
    """Reject bundles whose phase, procedure settings or identities drifted.

    Validate only after the caller has gated the data-access boundary. This is
    an additional bundle check, not a mechanism that can hide files from users.
    """
    frozen = load_frozen_evaluation(directory, verify_current_artifacts=True)
    spec = frozen.specification
    if spec.accounting_contract != "complete_panel_v1":
        raise ValueError("Lifecycle freeze cannot authorize a complete-panel v1 bundle")
    # Read policy metadata first. In particular an absent claim must fail
    # before the full loader opens any reserved return observations.
    manifest = _read_json((bundle_path / "manifest.json").read_bytes())
    experiment = manifest["experiment"]
    holdout = experiment["holdout"]
    if (
        holdout["start_session"] != str(spec.holdout_first_session)
        or holdout["end_session"] != str(spec.holdout_last_session)
        or experiment["universe_policy"] != spec.universe_policy
        or experiment["procedure_frozen"] is not True
    ):
        raise ValueError(
            "Run holdout/universe policy differs from the frozen procedure"
        )
    first = date.fromisoformat(manifest["first_evaluation_session"])
    last = date.fromisoformat(manifest["last_evaluation_session"])
    if experiment["phase"] == "development":
        guard_development_range(frozen, first_session=first, last_session=last)
    elif experiment["phase"] == "final_holdout":
        _verify_claim(frozen)
        if first != spec.holdout_first_session or last != spec.holdout_last_session:
            raise ValueError("Final bundle must cover the entire predeclared holdout")
    else:
        raise ValueError(
            "Frozen evaluation requires development or final_holdout phase"
        )
    if (
        manifest["assets"] != list(spec.asset_ids)
        or manifest["calendar"] != spec.calendar
        or manifest["initial_capital"] != spec.initial_capital
        or manifest["max_weight"] != spec.max_weight
        or manifest["cost_bps_per_side"] not in spec.cost_bps_per_side
        or manifest["strategy"] != "fixed"
    ):
        raise ValueError("Run settings differ from the frozen subset procedure")
    metadata = manifest["provenance"]["metadata"]
    supplied_selection = metadata.get("selection")
    strategy = "subset"
    if isinstance(supplied_selection, dict):
        for name, method in COMPARISON_METHODS.items():
            if supplied_selection.get("method") == method:
                strategy = name
                break
    if strategy not in spec.comparison_strategies:
        raise ValueError("Run comparison strategy was not declared in the freeze")
    if strategy == "subset":
        selection = {
            "method": spec.selection_method,
            "subset_size": spec.subset_size,
            "candidate_score_budget": spec.candidate_score_budget,
            "training_observations": spec.training_observations,
        }
    else:
        selection = {
            "method": COMPARISON_METHODS[strategy],
            "subset_size": None,
            "candidate_score_budget": 0,
            "training_observations": spec.training_observations,
        }
    # JSON equality must distinguish false from 0 and true from 1.
    if (
        _json(supplied_selection) != _json(selection)
        or metadata.get("frozen_evaluation_sha256") != frozen.fingerprint
    ):
        raise ValueError(
            "Run selection settings/fingerprint differ from the frozen procedure"
        )
    if metadata.get("synthetic_data") is not spec.synthetic_data:
        raise ValueError("Run data-origin policy differs from the freeze")
    return load_run_bundle(bundle_path)


def validate_frozen_lifecycle_bundle(
    directory: Path, bundle_path: Path
) -> LifecycleBundle:
    """Gate frozen lifecycle policy before opening observations or source history.

    The separate research validator regenerates the history/eligibility schedule.
    This layer binds its exported settings and retained bytes to the frozen
    accounting procedure; it never reads history before final-claim validation.
    """
    frozen = load_frozen_evaluation(directory, verify_current_artifacts=True)
    spec = frozen.specification
    if spec.accounting_contract != "lifecycle_v2":
        raise ValueError("Complete-panel freeze cannot authorize lifecycle accounting")
    research = _read_json(_inside(bundle_path, "research.json"))
    _fields(
        research,
        {
            "schema_version",
            "kind",
            "strategy",
            "assets",
            "calendar",
            "valuation_start_session",
            "first_evaluation_session",
            "last_evaluation_session",
            "max_weight",
            "run_id",
            "currency",
            "initial_capital",
            "cost_bps_per_side",
            "provenance",
            "software",
            "experiment",
            "sha256",
        },
        "Lifecycle research record",
    )
    if (
        type(research["schema_version"]) is not int
        or research["schema_version"] != 1
        or research["kind"] != "portfolio-lifecycle-research"
    ):
        raise ValueError("Unsupported lifecycle research schema/kind")
    _validate_records(research)
    experiment = research["experiment"]
    holdout = experiment["holdout"]
    if (
        holdout["start_session"] != str(spec.holdout_first_session)
        or holdout["end_session"] != str(spec.holdout_last_session)
        or experiment["universe_policy"] != spec.universe_policy
        or experiment["procedure_frozen"] is not True
    ):
        raise ValueError("Lifecycle holdout/universe policy differs from the freeze")
    first = date.fromisoformat(research["first_evaluation_session"])
    last = date.fromisoformat(research["last_evaluation_session"])
    if (
        str(first) != research["first_evaluation_session"]
        or str(last) != research["last_evaluation_session"]
    ):
        raise ValueError("Lifecycle research dates must be exact ISO labels")
    if experiment["phase"] == "development":
        guard_development_range(frozen, first_session=first, last_session=last)
    elif experiment["phase"] == "final_holdout":
        _verify_claim(frozen)
        if first != spec.holdout_first_session or last != spec.holdout_last_session:
            raise ValueError(
                "Final lifecycle bundle must cover the entire frozen holdout"
            )
    else:
        raise ValueError(
            "Frozen lifecycle research requires development or final_holdout"
        )
    strategy = research["strategy"]
    if strategy not in spec.comparison_strategies:
        raise ValueError("Lifecycle comparison strategy was not declared in the freeze")
    metadata = research["provenance"]["metadata"]
    if strategy == "subset":
        selection = {
            "method": spec.selection_method,
            "subset_size": spec.subset_size,
            "candidate_score_budget": spec.candidate_score_budget,
            "training_observations": spec.training_observations,
        }
    else:
        selection = {
            "method": COMPARISON_METHODS[strategy],
            "subset_size": None,
            "candidate_score_budget": 0,
            "training_observations": spec.training_observations,
        }
    if (
        _json(metadata.get("selection")) != _json(selection)
        or metadata.get("frozen_evaluation_sha256") != frozen.fingerprint
        or metadata.get("synthetic_data") is not spec.synthetic_data
        or metadata.get("accounting_contract") != spec.accounting_contract
        or metadata.get("history_policy") != spec.history_policy
    ):
        raise ValueError(
            "Lifecycle selection/source/accounting policy differs from freeze"
        )
    _text(research["run_id"], "run_id")
    capital = _number(research["initial_capital"], "initial_capital")
    cap = _number(research["max_weight"], "max_weight")
    cost = _number(research["cost_bps_per_side"], "cost_bps_per_side")
    if (
        research["assets"] != list(spec.asset_ids)
        or research["calendar"] != spec.calendar
        or research["currency"] != "USD"
        or capital != spec.initial_capital
        or cap != spec.max_weight
        or cost not in spec.cost_bps_per_side
    ):
        raise ValueError("Lifecycle research settings differ from frozen procedure")
    if (
        "lockfile" in frozen.artifacts
        and research["software"]["lockfile_sha256"]
        != frozen.artifacts["lockfile"]["sha256"]
    ):
        raise ValueError("Lifecycle software lockfile differs from frozen source")
    _fields(
        research["sha256"],
        {"manifest.json", "selection-audit.json", "lifecycle-history.json"},
        "Lifecycle research checksum inventory",
    )
    for name, expected in research["sha256"].items():
        _checksum(expected, f"research sha256[{name}]")
        if _digest(_inside(bundle_path, name)) != expected:
            raise ValueError(f"Lifecycle research checksum mismatch: {name}")
    source_hashes = research["provenance"]["source_sha256"]
    for name in ("selection-audit.json", "lifecycle-history.json"):
        if source_hashes.get(name) != research["sha256"][name]:
            raise ValueError("Lifecycle retained source hashes differ from provenance")
    bundle = load_lifecycle_bundle(bundle_path)
    manifest = bundle.manifest
    for field in (
        "run_id",
        "currency",
        "assets",
        "calendar",
        "initial_capital",
        "cost_bps_per_side",
        "max_weight",
    ):
        if manifest[field] != research[field]:
            raise ValueError(f"Lifecycle native/research {field} mismatch")
    if (
        manifest["schema_version"] != 2
        or manifest["kind"] != "portfolio-lifecycle-bundle"
        or manifest["bankruptcy_policy"] != BANKRUPTCY_POLICY
        or manifest["synthetic_data"] is not spec.synthetic_data
        or manifest["description"] != research["provenance"]["description"]
        or manifest["sessions"][0] != research["valuation_start_session"]
        or manifest["sessions"][1] != research["first_evaluation_session"]
        or manifest["sessions"][-1] != research["last_evaluation_session"]
    ):
        raise ValueError(
            "Lifecycle native accounting/date policy differs from research"
        )
    return bundle
