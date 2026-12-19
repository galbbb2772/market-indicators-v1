"""MASTER TOP 10/45/45. The October 24 weighted series is independent of the PB route."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path

from master_top_v218 import policy_score, top_proximity

VERSION = "MASTER-TOP-10-45-45"
WEIGHTS = {"policy": 0.10, "hl": 0.45, "top": 0.45}
REFERENCE = 55.0
FILENAME = "master_top_104545.json"


def score_factors(policy, hl, top_ratio):
    """All three factors must exist. Only Top goes to zero below 95%."""
    if not (math.isfinite(policy) and math.isfinite(hl) and math.isfinite(top_ratio)
            and 0 <= policy <= 100 and 0 <= hl <= 100 and 0 < top_ratio <= 1):
        raise ValueError("Incomplete or invalid 10/45/45 inputs")
    factors = {"policy": float(policy), "hl": float(hl), "top": 100 * top_proximity(top_ratio)}
    parts = {name: weight * factors[name] for name, weight in WEIGHTS.items()}
    score = parts["policy"] + parts["hl"] + parts["top"]
    return {"factors": factors, "contributions": parts, "weighted_score": score,
            "alert": score >= REFERENCE}


def current_observation(snapshot, breadth, prices, audit, status):
    # Take the raw 20-day breadth value and price ratio, not the rounded PB
    # output. DGS2 is quoted in percent to two decimals. No PB gates or lock.
    p = prices.loc[:snapshot.asof]
    if (len(p) < 1260 or str(p.index[-1].date()) != snapshot.asof
            or str(breadth.index[-1].date()) != snapshot.asof
            or status["breadth_session"] != snapshot.asof):
        raise ValueError("Unaligned weighted score inputs")
    policy = policy_score((snapshot.dgs2 - snapshot.dgs2_6m) * 100,
                          (snapshot.dgs2 - snapshot.dgs2_1m) * 100)
    hl = float(breadth.iloc[-1].hl_persistence)
    ratio = float(p.iloc[-1] / p.iloc[-1260:].max())
    return {
        "asof": snapshot.asof, **score_factors(policy, hl, ratio),
        "top_ratio": ratio, "sp500_close": snapshot.price_close,
        "sp500_high_60m": snapshot.price_60m_high, "new_highs": snapshot.new_highs,
        "new_lows": snapshot.new_lows, "rate_source": snapshot.rate_source,
        "price_source": snapshot.price_source, "breadth_source": snapshot.breadth_source,
        "input_audit": audit, "lag_sessions_at_recording": status["lag_sessions"],
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def record(out: Path, row, status):
    """Append first observations only. Preserve their original vintage on reruns."""
    schema = {"version": VERSION, "weights": WEIGHTS, "reference_threshold": REFERENCE}
    if out.exists():
        payload = json.loads(out.read_text(encoding="utf-8"))
        if any(payload.get(k) != v for k, v in schema.items()):
            raise ValueError("Unexpected 10/45/45 ledger identity")
        history = payload["history"]
        if (not history or payload["latest"]["asof"] != history[-1]["asof"]
                or history[-1]["asof"] > row["asof"]):
            raise ValueError("Invalid or regressing 10/45/45 ledger")
    else:
        payload = {**schema, "history": []}
        history = payload["history"]
    if history and history[-1]["asof"] == row["asof"]:
        if payload["feed_status"] == status:
            print("10/45/45: keeping first observation", row["asof"], history[-1]["weighted_score"])
            return
    else:
        payload["latest"] = row
        history.append({k: row[k] for k in ("asof", "weighted_score", "factors", "alert",
                       "recorded_at_utc", "lag_sessions_at_recording")} |
                       {k: row["input_audit"][k] for k in ("mode", "eligible_stocks", "total_stocks")})
    payload["feed_status"] = status
    data = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(data + "\n", encoding="utf-8")
    tmp.replace(out)
    print("MASTER TOP 10/45/45:", json.dumps(payload["latest"], ensure_ascii=False))
