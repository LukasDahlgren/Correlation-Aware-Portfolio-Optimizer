"""Cached public-source acquisition for a declared current-directory pilot."""

import hashlib
import json
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import pandas as pd

from portfolio_lab.data.discovery import load_nasdaq_snapshot
from portfolio_lab.data.screening import (
    ClassificationEvidence,
    HistoryRequest,
    ScreeningHistory,
    candidate_id,
)

NASDAQ_MICS = {"Q": "XNGS", "G": "XNMS", "S": "XNCM"}
OPENFIGI_URL = "https://api.openfigi.com/v3/mapping"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
YAHOO_PROVIDER = "Yahoo Finance chart v8"
ACTIVITY_REFERENCE = (
    "Yahoo Close is split-only adjusted; Volume is inverse split adjusted. "
    "https://matplotlib.org/2.0.2/api/finance_api.html "
    "https://github.com/ranaroussi/yfinance/issues/2929; "
    "no dividend factor or additional volume adjustment is applied"
)


def _json(value: Any) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def openfigi_request(record: dict) -> dict | None:
    """Use the actual Nasdaq segment, not its non-mapping parent MIC XNAS."""
    if record["is_etf"] or record["is_test"] or record["is_nextshares"]:
        return None
    if record["exchange_code"] == "N":
        mic = "XNYS"
    elif record["exchange_code"] == "Q":
        mic = NASDAQ_MICS.get(record["market_category"])
    else:
        return None
    if mic is None:
        return None
    return {
        "idType": "TICKER",
        "idValue": record["source_symbol"],
        "micCode": mic,
        "includeUnlistedEquities": False,
    }


def _fetch(request: Request, output: Path) -> dict:
    """Retain the exact body, including HTTP errors, before recording completion."""
    raw = b""
    error = None
    headers = {}
    status = None
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read(20 * 1024 * 1024 + 1)
            headers = dict(response.headers)
            status = response.status
        if len(raw) > 20 * 1024 * 1024:
            error = "Response exceeds 20 MiB"
    except HTTPError as failure:
        raw = failure.read(20 * 1024 * 1024 + 1)
        headers = dict(failure.headers)
        status = failure.code
        error = f"HTTP {failure.code}"
    except OSError as failure:
        error = f"{type(failure).__name__}: {failure}"
    output.mkdir(parents=True, exist_ok=False)
    (output / "response.bin").write_bytes(raw)
    metadata = {
        "url": request.full_url,
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
        "status": status,
        "error": error,
        "headers": headers,
        "response_sha256": hashlib.sha256(raw).hexdigest(),
    }
    (output / "metadata.json").write_bytes(_json(metadata))
    return metadata


def acquire_classifications(
    directory: Path, output: Path, *, interval_seconds: float = 2.6
) -> None:
    """Acquire all supported records, 10 jobs/request, at fewer than 25 calls/min.

    Resume completed batches without refetching. There are no automatic retries;
    errors remain in the cache. A new attempt must be separately declared.
    """
    if interval_seconds < 2.6:
        raise ValueError("OpenFIGI request interval must be at least 2.6 seconds")
    snapshot = load_nasdaq_snapshot(directory)
    jobs = []
    for record in snapshot.records:
        request = openfigi_request(record)
        if request is not None:
            jobs.append({"candidate_id": candidate_id(record), "request": request})
    if len(jobs) > 10000:
        raise ValueError("Classification request ceiling is 10,000 jobs")
    output.mkdir(parents=True, exist_ok=True)
    plan = {
        "directory_sha256": hashlib.sha256(
            (directory / "metadata.json").read_bytes()
        ).hexdigest(),
        "jobs": jobs,
        "batch_size": 10,
        "interval_seconds": interval_seconds,
        "retries": 0,
        "timeout_seconds": 30,
    }
    plan_bytes = _json(plan)
    plan_path = output / "plan.json"
    if plan_path.exists() and plan_path.read_bytes() != plan_bytes:
        raise ValueError(
            "Classification cache plan differs; use a new output directory"
        )
    plan_path.write_bytes(plan_bytes)
    last_started = None
    for start in range(0, len(jobs), 10):
        batch = jobs[start : start + 10]
        path = output / f"{start // 10:05d}"
        if (path / "metadata.json").is_file():
            continue
        if path.exists():
            raise ValueError(f"Incomplete classification batch: {path}")
        if last_started is not None:
            delay = interval_seconds - (time.monotonic() - last_started)
            if delay > 0:
                time.sleep(delay)
        last_started = time.monotonic()
        payload = _json([job["request"] for job in batch])
        request = Request(
            OPENFIGI_URL,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        metadata = _fetch(request, path)
        (path / "jobs.json").write_bytes(_json(batch))
        print(
            f"OpenFIGI {min(start + 10, len(jobs))}/{len(jobs)}; {metadata['status']}",
            flush=True,
        )
        if metadata["error"]:
            (output / "failed.json").write_bytes(_json(metadata))
            raise ValueError(f"OpenFIGI stopped: {metadata['error']}; retained {path}")
    (output / "complete.json").write_bytes(
        _json({"job_count": len(jobs), "batch_count": (len(jobs) + 9) // 10})
    )


def classification_cache(
    output: Path, *, require_complete: bool = True
) -> dict[str, ClassificationEvidence]:
    """Read original batch bodies with explicit response indices."""
    if require_complete and not (output / "complete.json").is_file():
        raise ValueError("Classification acquisition is incomplete")
    evidence = {}
    plan = json.loads((output / "plan.json").read_bytes())
    if require_complete:
        completion = json.loads((output / "complete.json").read_bytes())
        expected = {
            "job_count": len(plan["jobs"]),
            "batch_count": (len(plan["jobs"]) + 9) // 10,
        }
        if completion != expected:
            raise ValueError(
                "Classification completion counts differ from request plan"
            )
    for start in range(0, len(plan["jobs"]), 10):
        path = output / f"{start // 10:05d}"
        if not (path / "jobs.json").is_file():
            if require_complete:
                raise ValueError(f"Missing completed classification batch: {path}")
            continue
        metadata = json.loads((path / "metadata.json").read_bytes())
        raw = (path / "response.bin").read_bytes()
        if hashlib.sha256(raw).hexdigest() != metadata["response_sha256"]:
            raise ValueError(f"Classification checksum mismatch: {path}")
        jobs = json.loads((path / "jobs.json").read_bytes())
        if jobs != plan["jobs"][start : start + 10]:
            raise ValueError(f"Classification request mapping mismatch: {path}")
        if metadata["error"] is None:
            response = json.loads(raw)
            if not isinstance(response, list) or len(response) != len(jobs):
                raise ValueError(f"Classification response job count mismatch: {path}")
        for index, job in enumerate(jobs):
            evidence[job["candidate_id"]] = ClassificationEvidence(
                job["request"],
                raw,
                datetime.fromisoformat(metadata["retrieved_at_utc"]),
                error=metadata["error"],
                response_index=index,
            )
    return evidence


def yahoo_url(request: HistoryRequest) -> str:
    start = datetime.combine(request.start_inclusive, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(request.end_exclusive, datetime.min.time(), tzinfo=UTC)
    query = urlencode(
        {
            "period1": int(start.timestamp()),
            "period2": int(end.timestamp()),
            "interval": "1d",
            "events": "div,splits",
            "includeAdjustedClose": "true",
        }
    )
    return YAHOO_CHART + quote(request.provider_symbol, safe="") + "?" + query


def parse_yahoo_screening(
    raw: bytes, request: HistoryRequest, retrieved_at: datetime, *, exchange_mic: str
) -> ScreeningHistory:
    """Preserve missing volume instead of applying yfinance's zero conversion."""
    payload = json.loads(raw)
    chart = payload["chart"]
    if (
        chart.get("error") is not None
        or not isinstance(chart.get("result"), list)
        or len(chart["result"]) != 1
    ):
        raise ValueError("Yahoo returned a history error or ambiguous result")
    result = chart["result"][0]
    metadata = result["meta"]
    expected_exchanges = {"XNYS": {"NYQ"}, "XNAS": {"NMS", "NGM", "NCM"}}
    if (
        metadata.get("symbol") != request.provider_symbol
        or metadata.get("exchangeName") not in expected_exchanges[exchange_mic]
        or metadata.get("instrumentType") != "EQUITY"
        or metadata.get("exchangeTimezoneName") != "America/New_York"
    ):
        raise ValueError("Yahoo symbol/exchange/type/timezone identity is unverified")
    sessions = pd.to_datetime(result["timestamp"], unit="s", utc=True)
    sessions = sessions.tz_convert("America/New_York").tz_localize(None).normalize()
    if (sessions < pd.Timestamp(request.start_inclusive)).any() or (
        sessions >= pd.Timestamp(request.end_exclusive)
    ).any():
        raise ValueError("Yahoo returned observations outside the training request")
    indicators = result["indicators"]
    if len(indicators["quote"]) != 1 or len(indicators["adjclose"]) != 1:
        raise ValueError("Yahoo history must contain one quote/adjusted-close series")
    quotes = indicators["quote"][0]
    observations = pd.DataFrame(
        {
            "adjusted_close": indicators["adjclose"][0]["adjclose"],
            "close": quotes["close"],
            "volume": quotes["volume"],
        },
        index=sessions,
    )
    return ScreeningHistory(
        observations,
        raw,
        YAHOO_PROVIDER,
        metadata["symbol"],
        metadata["currency"],
        request.calendar,
        exchange_mic,
        "split_adjusted_close_times_inverse_split_adjusted_volume",
        ACTIVITY_REFERENCE,
        retrieved_at,
    )


def _no_history(raw: bytes) -> str | None:
    """Only an explicit chart data-unavailability message is a data exclusion."""
    try:
        error = json.loads(raw)["chart"]["error"]
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    description = error.get("description")
    if code not in ("Not Found", "Bad Request") or not isinstance(description, str):
        return None
    if description.startswith(
        "Data doesn't exist for startDate"
    ) or description.startswith("No data found, symbol may be delisted"):
        return description
    return None


def _read_response(path: Path) -> tuple[bytes, dict]:
    metadata = json.loads((path / "metadata.json").read_bytes())
    raw = (path / "response.bin").read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata["response_sha256"]:
        raise ValueError(f"Cached source checksum mismatch: {path}")
    return raw, metadata


def _search_identity(raw: bytes, symbol: str, exchange_mic: str) -> bool:
    expected = {
        "XNYS": {"NYQ", "NYSE"},
        "XNAS": {"NMS", "NGM", "NCM", "NAS", "NASDAQ"},
    }
    matches = []
    for result in json.loads(raw).get("quotes", []):
        if (
            result.get("symbol") == symbol
            and result.get("exchange") in expected[exchange_mic]
            and result.get("quoteType") == "EQUITY"
        ):
            matches.append(result)
    return len(matches) == 1


def cached_yahoo_history(
    path: Path, request: HistoryRequest, *, exchange_mic: str
) -> ScreeningHistory:
    raw, metadata = _read_response(path)
    if metadata["status"] not in (200, 400, 404):
        raise ValueError(f"Yahoo acquisition failed: {metadata['error']}")
    unavailable = _no_history(raw)
    if unavailable is not None:
        identity_raw, identity_metadata = _read_response(path / "identity")
        if identity_metadata["error"] or not _search_identity(
            identity_raw, request.provider_symbol, exchange_mic
        ):
            raise ValueError(
                "Yahoo identity could not be verified for unavailable history"
            )
        frame = pd.DataFrame(
            columns=["adjusted_close", "close", "volume"], index=pd.DatetimeIndex([])
        )
        return ScreeningHistory(
            frame,
            raw,
            YAHOO_PROVIDER,
            request.provider_symbol,
            None,
            request.calendar,
            exchange_mic,
            "split_adjusted_close_times_inverse_split_adjusted_volume",
            ACTIVITY_REFERENCE,
            datetime.fromisoformat(metadata["retrieved_at_utc"]),
            unavailable_reason=unavailable,
        )
    if metadata["error"]:
        raise ValueError(f"Yahoo acquisition failed: {metadata['error']}")
    return parse_yahoo_screening(
        raw,
        request,
        datetime.fromisoformat(metadata["retrieved_at_utc"]),
        exchange_mic=exchange_mic,
    )


def acquire_histories(
    directory: Path,
    classification_path: Path,
    output: Path,
    decision: date,
    *,
    interval_seconds: float = 0.25,
) -> None:
    """Follow completed classification batches; fetch only common-stock training data.

    This stage caches every response and error. Final selection reads this cache
    and fails if any acquisition failure is unresolved. It never chooses names
    based on later data or silently retries unsuccessful requests.
    """
    from portfolio_lab.data.screening import classification_decision, screening_sessions

    if interval_seconds < 0.25:
        raise ValueError("History requests must be at least 0.25 seconds apart")
    snapshot = load_nasdaq_snapshot(directory)
    records = {}
    indices = {}
    for index, record in enumerate(snapshot.records):
        identity = candidate_id(record)
        records[identity] = record
        indices[identity] = index
    sessions = screening_sessions(decision, "XNYS")
    plan = json.loads((classification_path / "plan.json").read_bytes())
    acquisition_plan = {
        "decision_session": str(decision),
        "start_inclusive": str(sessions[0].date()),
        "end_exclusive": str(decision + pd.Timedelta(days=1)),
        "classification_plan_sha256": hashlib.sha256(
            (classification_path / "plan.json").read_bytes()
        ).hexdigest(),
        "interval_seconds": interval_seconds,
        "retries": 0,
        "concurrency": 1,
        "timeout_seconds": 30,
    }
    output.mkdir(parents=True, exist_ok=True)
    plan_path = output / "plan.json"
    if plan_path.exists() and plan_path.read_bytes() != _json(acquisition_plan):
        raise ValueError("History acquisition plan differs from cache")
    plan_path.write_bytes(_json(acquisition_plan))
    completed = 0
    failures = 0
    request_count = len(list(output.glob("*/metadata.json"))) + len(
        list(output.glob("*/identity/metadata.json"))
    )
    last_started = None
    for start in range(0, len(plan["jobs"]), 10):
        batch_path = classification_path / f"{start // 10:05d}"
        while not (batch_path / "jobs.json").is_file():
            if (classification_path / "failed.json").is_file():
                raise ValueError(
                    "Classification acquisition stopped; histories remain incomplete"
                )
            time.sleep(1)
        batch_raw, batch_metadata = _read_response(batch_path)
        jobs = json.loads((batch_path / "jobs.json").read_bytes())
        for response_index, job in enumerate(jobs):
            identity = job["candidate_id"]
            record = records[identity]
            evidence = ClassificationEvidence(
                job["request"],
                batch_raw,
                datetime.fromisoformat(batch_metadata["retrieved_at_utc"]),
                error=batch_metadata["error"],
                response_index=response_index,
            )
            reasons, _ = classification_decision(record, evidence)
            if reasons:
                continue
            mic = "XNYS" if record["exchange_code"] == "N" else "XNAS"
            request = HistoryRequest(
                identity,
                record["source_symbol"],
                sessions[0].date(),
                (pd.Timestamp(decision) + pd.Timedelta(days=1)).date(),
                "USD",
                "XNYS",
            )
            path = output / f"{indices[identity]:05d}"
            if not (path / "metadata.json").is_file():
                if last_started is not None:
                    delay = interval_seconds - (time.monotonic() - last_started)
                    if delay > 0:
                        time.sleep(delay)
                last_started = time.monotonic()
                fetch_request = Request(
                    yahoo_url(request), headers={"User-Agent": "Mozilla/5.0"}
                )
                if request_count >= 10000:
                    raise ValueError(
                        "History acquisition reached the 10,000-request ceiling"
                    )
                request_count += 1
                _fetch(fetch_request, path)
                (path / "request.json").write_bytes(
                    _json(
                        {
                            "candidate_id": identity,
                            "symbol": request.provider_symbol,
                            "start_inclusive": str(request.start_inclusive),
                            "end_exclusive": str(request.end_exclusive),
                            "exchange_mic": mic,
                        }
                    )
                )
            raw, _ = _read_response(path)
            if (
                _no_history(raw) is not None
                and not (path / "identity/metadata.json").is_file()
            ):
                time.sleep(interval_seconds)
                url = "https://query1.finance.yahoo.com/v1/finance/search?" + urlencode(
                    {
                        "q": request.provider_symbol,
                        "quotesCount": 10,
                        "newsCount": 0,
                        "enableFuzzyQuery": "false",
                    }
                )
                _fetch(
                    Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                    path / "identity",
                )
            try:
                cached_yahoo_history(path, request, exchange_mic=mic)
            except (KeyError, TypeError, ValueError) as error:
                failures += 1
                (path / "failure.json").write_bytes(
                    _json({"candidate_id": identity, "detail": str(error)})
                )
            completed += 1
            if completed % 25 == 0:
                print(
                    f"Yahoo histories {completed}; "
                    f"acquisition/identity failures {failures}; "
                    f"classification batch {start // 10 + 1}",
                    flush=True,
                )
    (output / "complete.json").write_bytes(
        _json({"history_count": completed, "failure_count": failures})
    )
    print(
        f"Yahoo acquisition complete: {completed} histories, "
        f"{failures} acquisition failures",
        flush=True,
    )


def _mapping_verified(path: Path, request: HistoryRequest, mic: str) -> bool:
    raw, metadata = _read_response(path)
    if metadata["status"] not in (200, 400, 404):
        raise ValueError(f"Yahoo acquisition failed: {metadata['error']}")
    if _no_history(raw) is not None:
        identity_raw, identity_meta = _read_response(path / "identity")
        if identity_meta["error"]:
            raise ValueError(
                f"Yahoo identity acquisition failed: {identity_meta['error']}"
            )
        return _search_identity(identity_raw, request.provider_symbol, mic)
    if metadata["error"]:
        raise ValueError(f"Yahoo acquisition failed: {metadata['error']}")
    payload = json.loads(raw)["chart"]
    if payload.get("error") is not None or len(payload["result"]) != 1:
        raise ValueError("Invalid chart response during mapping validation")
    source = payload["result"][0]["meta"]
    exchanges = {"XNYS": {"NYQ"}, "XNAS": {"NMS", "NGM", "NCM"}}
    return (
        source.get("symbol") == request.provider_symbol
        and source.get("exchangeName") in exchanges[mic]
        and source.get("instrumentType") == "EQUITY"
        and source.get("exchangeTimezoneName") == "America/New_York"
    )


def freeze_market_pilot(
    directory: Path,
    classification_path: Path,
    history_path: Path,
    output: Path,
    *,
    decision: date,
    protocol_path: Path,
    synthetic_data: bool = False,
) -> Path:
    """Freeze from complete caches and retain the source/mapping audit."""
    from portfolio_lab.data.screening import (
        ProviderMapping,
        classification_decision,
        screening_sessions,
    )
    from portfolio_lab.research.pilot import (
        HistoryFailure,
        PilotConfig,
        build_pilot_snapshot,
        load_pilot_snapshot,
        select_pilot,
    )

    protocol = json.loads(protocol_path.read_bytes())
    if protocol.get("decision_session") != str(decision):
        raise ValueError("Decision differs from the declared acquisition protocol")
    if not (history_path / "complete.json").is_file():
        raise ValueError("History acquisition is incomplete")
    snapshot = load_nasdaq_snapshot(directory)
    classifications = classification_cache(classification_path)
    acquisition_plan = json.loads((classification_path / "plan.json").read_bytes())
    directory_hash = hashlib.sha256(
        (directory / "metadata.json").read_bytes()
    ).hexdigest()
    expected_jobs = []
    for record in snapshot.records:
        job = openfigi_request(record)
        if job is not None:
            expected_jobs.append({"candidate_id": candidate_id(record), "request": job})
    if (
        acquisition_plan["directory_sha256"] != directory_hash
        or acquisition_plan["jobs"] != expected_jobs
    ):
        raise ValueError("Classification cache does not cover the declared directory")
    sessions = screening_sessions(decision, "XNYS")
    mappings = {}
    cache_paths = {}
    listing_mics = {}
    acquisition_audit = []
    for index, record in enumerate(snapshot.records):
        identity = candidate_id(record)
        reasons, _ = classification_decision(record, classifications.get(identity))
        if reasons:
            acquisition_audit.append(
                {"candidate_id": identity, "classification_reasons": reasons}
            )
            continue
        request = HistoryRequest(
            identity,
            record["source_symbol"],
            sessions[0].date(),
            (pd.Timestamp(decision) + pd.Timedelta(days=1)).date(),
            "USD",
            "XNYS",
        )
        path = history_path / f"{index:05d}"
        raw, metadata = _read_response(path)
        cache_paths[identity] = path
        mic = "XNYS" if record["exchange_code"] == "N" else "XNAS"
        listing_mics[identity] = mic
        reference = f"{metadata['url']}; raw SHA-256 {hashlib.sha256(raw).hexdigest()}"
        verified = False
        error = None
        try:
            verified = _mapping_verified(path, request, mic)
        except (KeyError, TypeError, ValueError) as failure:
            error = str(failure)
        if error:
            # Keep unresolved acquisition errors in the selection, so the builder
            # records fetch_failed and cannot freeze a surviving-stock substitute.
            mappings[identity] = ProviderMapping(
                request.provider_symbol, reference + "; acquisition unresolved"
            )
        elif verified:
            if _no_history(raw) is not None:
                identity_raw, identity_metadata = _read_response(path / "identity")
                reference += (
                    f"; identity {identity_metadata['url']}; "
                    f"SHA-256 {hashlib.sha256(identity_raw).hexdigest()}"
                )
            mappings[identity] = ProviderMapping(request.provider_symbol, reference)
        else:
            mappings[identity] = ProviderMapping(
                "", reference + "; no exact supported provider identity"
            )
        acquisition_audit.append(
            {
                "candidate_id": identity,
                "classification_reasons": [],
                "provider_mapping_verified": verified,
                "acquisition_error": error,
                "history_url": metadata["url"],
                "history_response_sha256": metadata["response_sha256"],
                "unavailable_history": _no_history(raw),
            }
        )
    software = {}
    repository = Path(__file__).resolve().parents[3]
    for filename in (
        "src/portfolio_lab/data/market_pilot.py",
        "src/portfolio_lab/data/screening.py",
        "src/portfolio_lab/research/pilot.py",
        "src/portfolio_lab/data/calendar.py",
        "pyproject.toml",
        "uv.lock",
    ):
        software[filename] = hashlib.sha256(
            (repository / filename).read_bytes()
        ).hexdigest()
    source_manifest = {
        "software_sha256": software,
        "protocol_sha256": hashlib.sha256(protocol_path.read_bytes()).hexdigest(),
        "decision_session": str(decision),
        "candidate_acquisition_audit": acquisition_audit,
        "sha256": {},
    }
    for prefix, root in (
        ("classifications", classification_path),
        ("histories", history_path),
    ):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                name = prefix + "/" + path.relative_to(root).as_posix()
                source_manifest["sha256"][name] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
    implementation = protocol_path.parent / "source-implementation.json"
    if implementation.is_file():
        source_manifest["source_implementation_sha256"] = hashlib.sha256(
            implementation.read_bytes()
        ).hexdigest()
    source_manifest_path = protocol_path.parent / "source-manifest.json"
    if source_manifest_path.exists():
        if source_manifest_path.read_bytes() != _json(source_manifest):
            raise ValueError("Existing frozen source manifest differs")
    else:
        source_manifest_path.write_bytes(_json(source_manifest))

    def cached_fetch(request: HistoryRequest) -> ScreeningHistory:
        return cached_yahoo_history(
            cache_paths[request.candidate_id],
            request,
            exchange_mic=listing_mics[request.candidate_id],
        )

    config = PilotConfig(decision, YAHOO_PROVIDER, synthetic_data=synthetic_data)
    result_path = build_pilot_snapshot(
        directory, classifications, mappings, cached_fetch, config, output
    )
    # Reparse the retained provider bytes again rather than relying only on the
    # normalized observations saved inside the pilot snapshot.
    replay_histories = {}
    for identity, mapping in mappings.items():
        if not mapping.symbol:
            continue
        request = HistoryRequest(
            identity,
            mapping.symbol,
            sessions[0].date(),
            (pd.Timestamp(decision) + pd.Timedelta(days=1)).date(),
            "USD",
            "XNYS",
        )
        try:
            replay_histories[identity] = cached_fetch(request)
        except (KeyError, TypeError, ValueError) as failure:
            replay_histories[identity] = HistoryFailure(
                "history_fetch_failed", f"{type(failure).__name__}: {failure}"
            )
    replay = select_pilot(snapshot, classifications, mappings, replay_histories, config)
    loaded = load_pilot_snapshot(result_path)
    if replay != loaded:
        raise ValueError("Raw source replay differs from frozen pilot audit")
    verification = {
        "schema_version": 1,
        "raw_source_reselection_matches": True,
        "source_manifest_sha256": hashlib.sha256(
            source_manifest_path.read_bytes()
        ).hexdigest(),
        "pilot_manifest_sha256": hashlib.sha256(
            (result_path / "metadata.json").read_bytes()
        ).hexdigest(),
        "decision_session": str(decision),
        "candidate_count": len(loaded.candidates),
        "selected_ids": list(loaded.selected_ids),
    }
    verification_path = protocol_path.parent / "verification.json"
    if verification_path.exists() and verification_path.read_bytes() != _json(
        verification
    ):
        raise ValueError("Existing verification differs from this pilot")
    verification_path.write_bytes(_json(verification))
    return result_path
