"""Two-month retrospective replay. Not a live Forward record.
Never substitutes other universes or shortens frozen lookbacks.
"""
import json, math, os
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import numpy as np
from master_top_v218 import (
    fetch_marketparquet_stock_history, reconstruct_hilo, fetch_yahoo_close,
    fetch_dgs2, asof_value, policy_score, top_proximity, route_score,
    HL_GATE, TOP_ELIGIBLE, TRIGGER_THRESHOLD, VERSION, FREEZE_DATE,
)

START, END = "2026-10-15", "2026-12-14"
OUT = Path("docs/data/master_top_v218_replay_20261015_20261214.json")

def main():
    key = os.environ.get("MARKETPARQUET_API_KEY", "").strip()
    if not key:
        raise RuntimeError("MARKETPARQUET_API_KEY missing")
    stock = fetch_marketparquet_stock_history(key)
    # Optional earlier source must be an independently verified StockDaily archive.
    # No legacy mixed-universe warmup is accepted in this run.
    breadth = reconstruct_hilo(stock)
    price = fetch_yahoo_close("^GSPC", years=6)
    rates = fetch_dgs2()
    sessions = price.loc[START:END].index
    if not len(sessions):
        raise RuntimeError("No SP500 sessions in requested period")
    rows = []
    for day in sessions:
        p = price.loc[:day]
        r = rates.loc[:day]
        if len(p) < 1260 or r.empty or (day-r.index[-1]).days > 4:
            rows.append({"asof": str(day.date()), "score": None, "status": "price_or_rate_unavailable"})
            continue
        prior = breadth.loc[breadth.index < day]
        ratio = float(p.iloc[-1] / p.iloc[-1260:].max())
        d1 = (asof_value(r, day)-asof_value(r, day-pd.DateOffset(months=1)))*100
        d6 = (asof_value(r, day)-asof_value(r, day-pd.DateOffset(months=6)))*100
        policy = policy_score(d6,d1)
        upper = policy * math.sqrt(top_proximity(ratio)) if ratio >= TOP_ELIGIBLE else 0.0
        row = {"asof": str(day.date()), "policy": round(policy,4), "top_ratio": round(ratio,6),
               "sp500_close": round(float(p.iloc[-1]),4), "dgs2_asof": str(r.index[-1].date()),
               "available_prior_sessions": len(prior), "hl_persistence": None, "score": None,
               "conditional_score_lower_bound": 0.0, "conditional_score_upper_bound": round(upper,4),
               "trigger_possible_given_observed_components": upper >= TRIGGER_THRESHOLD,
               "status": "insufficient_stock_daily_warmup"}
        if day in breadth.index:
            b = breadth.loc[day]
            row["eligible_stocks"] = int(b["hilo_eligible"])
            # At least 252 prior sessions and frozen 15 valid H/L observations within 20.
            if len(prior)>=252 and int(b["hilo_eligible"])>0 and np.isfinite(b["hl_persistence"]):
                hl = float(b["hl_persistence"])
                score = route_score(policy,hl,ratio)
                row.update(hl_persistence=round(hl,4), score=round(score,4), triggered=score>=TRIGGER_THRESHOLD,
                           new_highs=int(b["new_highs"]),new_lows=int(b["new_lows"]),
                           status="retrospective_reconstructed_not_live")
        else:
            row["status"]="missing_stock_daily_session"
        rows.append(row)
    payload={"version":VERSION,"freeze_date":FREEZE_DATE,"record_type":"historical_replay_not_forward",
             "start":START,"end":END,"generated_at_utc":datetime.now(timezone.utc).isoformat(),
             "sources":{"breadth":"MarketParquet stock_daily","price":"Yahoo ^GSPC","rates":"FRED DGS2"},
             "stock_daily_first":str(breadth.index[0].date()),"stock_daily_last":str(breadth.index[-1].date()),
             "stock_daily_sessions":len(breadth),"requested_sessions":len(rows),
             "computed_scores":sum(x["score"] is not None for x in rows),
             "note":"Missing breadth is null, never zero. Bounds assume frozen HL in [0,100]; not observed scores. Historical data may include revisions and is not point-in-time Forward. No mixed-universe legacy data or raw vendor data is published.",
             "history":rows}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False))

if __name__=="__main__":
    main()
