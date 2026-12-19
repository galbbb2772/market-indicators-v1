"""Append daily closes to the chart. Never score or modify an observation here."""
from datetime import date
from pathlib import Path
import json
import math
from master_top_v218 import fetch_yahoo_close
from master_top_104545 import FILENAME, VERSION, WEIGHTS

ROOT = Path(__file__).parent / 'docs' / 'data'
CUTOFF = "2026-12-18"
SYMBOLS = ("^GSPC", "^IXIC", "^DJI")


def merge(ledger, prior, get=fetch_yahoo_close):
    if ledger["version"] != VERSION or ledger["weights"] != WEIGHTS:
        raise ValueError("Unknown score ledger")
    end = ledger["latest"]["asof"]
    dates = {x["asof"]: x for x in ledger["history"] if CUTOFF < x["asof"] <= end}
    rows = {x[0]: x for x in prior}
    if len(rows) != len(prior) or any(t <= CUTOFF or t > end for t in rows):
        raise ValueError("Unexpected chart tail")
    if end <= CUTOFF:
        return prior
    # Fetch enough history to retry all pending index observations after outages.
    years = date.fromisoformat(end).year - date.fromisoformat(CUTOFF).year + 1
    for i, symbol in enumerate(SYMBOLS, start=1):
        try:
            values = get(symbol, years=years).items()
            for timestamp, close in values:
                day = str(timestamp.date())
                if CUTOFF < day <= end and math.isfinite(close) and close > 0:
                    row = rows.setdefault(day, [day]+[None]*8)
                    if row[i] is None:
                        row[i] = round(float(close), 2)
        except Exception as exc:
            print(f"::warning::{symbol} not refreshed ({type(exc).__name__}). Will retry.")
    for day, obs in dates.items():
        row = rows.setdefault(day, [day]+[None]*8)
        row[4:] = [obs["weighted_score"], None, *(obs["factors"][k] for k in ("policy","hl","top"))]
        if day == end:
            row[1] = round(ledger["latest"]["sp500_close"], 2)
    if any(None in row[1:5] for row in rows.values()):
        print("::warning::Incomplete day in overlay. Missing values are left blank.")
    return [rows[t] for t in sorted(rows)]


if __name__ == "__main__":
    history = json.loads((ROOT / "master_top_index_history.json").read_text())
    assert len(history) == 6782 and history[-1][0] == CUTOFF
    assert all(a[0] < b[0] for a,b in zip(history, history[1:]))
    assert all(len(r) == 9 and 0 <= r[4] <= 100 for r in history)
    ledger = json.loads((ROOT / FILENAME).read_text())
    file = ROOT / "master_top_chart_forward.json"
    merged = merge(ledger, json.loads(file.read_text()))
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, allow_nan=False, separators=(",",":")) + "\n")
    tmp.replace(file)
    print("Index overlay", len(history), "+", len(merged), "through", (merged or history)[-1][0])
