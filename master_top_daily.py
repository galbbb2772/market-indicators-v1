"""Warm up the unmodified MASTER TOP V2.1.8 scorer and retain native overlap."""
from __future__ import annotations

import gzip
import io
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import master_top_v218 as model
import master_top_104545 as weighted
import master_top_warmup as legacy

COLUMNS = ["date", "symbol", "close"]
CONTEXT = b"market-indicators-v1/MASTER_TOP_V218/native-prefix/v1"
# These are storage limits. The scoring window remains in master_top_v218.py.
NATIVE_DAYS = 320
OVERLAP_BUFFER = 65
FULL_WINDOW = 252 + 20


def clean(data):
    df = data[COLUMNS].copy()
    df["date"] = pd.to_datetime(df.date, errors="raise").dt.tz_localize(None).dt.normalize()
    df["symbol"] = df.symbol.astype("string").str.strip()
    df["close"] = pd.to_numeric(df.close, errors="raise").astype(float)
    if (df.empty or df.isna().any().any() or df.symbol.eq("").any()
            or not np.isfinite(df.close).all() or df.close.le(0).any()
            or df.duplicated(["date", "symbol"]).any()):
        raise ValueError("Invalid or duplicate daily stock rows")
    return df


def prepend(old, live):
    """Apply the research bridge's quality checks only to the missing prefix."""
    start, end = live.date.min(), live.date.max()
    prefix = old.loc[old.date < start]
    if prefix.empty:
        return live, {"added_sessions": 0, "added_symbols": 0}
    ov = old.loc[(old.date >= start) & (old.date < end)].merge(
        live, on=["date", "symbol"], suffixes=("_old", "_live"), validate="one_to_one"
    )
    ov["ratio"] = ov.close_live / ov.close_old
    stats = ov.groupby("symbol").ratio.agg(["size", "median", "min", "max"])
    valid = stats.loc[(stats["size"] >= 10) &
                      (stats["min"] / stats["median"] >= 0.995) &
                      (stats["max"] / stats["median"] <= 1.005)]
    pre = prefix.join(valid[["median"]], on="symbol", how="inner")
    if pre.empty:
        raise ValueError("No validated price overlap for the missing prefix")
    pre["close"] = pre.close * pre["median"]
    audit = {"overlap_sessions": int(ov.date.nunique()), "matched_symbols": len(stats),
             "accepted_symbols": len(valid), "rejected_symbols": len(stats) - len(valid),
             "added_sessions": int(pre.date.nunique()), "added_symbols": int(pre.symbol.nunique()),
             "added_rows": len(pre)}
    return pd.concat([pre[COLUMNS], live], ignore_index=True), audit


def cipher(secret, salt):
    if not secret:
        raise ValueError("Missing state encryption key")
    key = HKDF(algorithm=SHA256(), length=32, salt=salt, info=CONTEXT).derive(secret.encode())
    return AESGCM(key)


def seal(native, api_first, secret):
    # Keep only what will age out of the API plus an overlap for price normalization.
    dates = pd.DatetimeIndex(native.date.unique()).sort_values()
    prefix = native[native.date.isin(dates[-NATIVE_DAYS:]) &
                    native.date.isin(dates[dates < api_first].union(dates[dates >= api_first][:OVERLAP_BUFFER]))]
    plain = gzip.compress(prefix[COLUMNS].to_csv(index=False).encode(), compresslevel=3)
    salt, nonce = os.urandom(32), os.urandom(12)
    return salt + nonce + cipher(secret, salt).encrypt(nonce, plain, CONTEXT)


def unseal(blob, secret):
    plain = cipher(secret, blob[:32]).decrypt(blob[32:44], blob[44:], CONTEXT)
    return clean(pd.read_csv(io.BytesIO(plain), compression="gzip", keep_default_na=False,
                             dtype={"symbol": "string"}, converters={"close": float}))


def prepare(live, saved=None, load_seed=legacy.load_seed):
    live = clean(live)
    native = live
    audit = {"api_first": str(live.date.min().date()), "api_last": str(live.date.max().date()),
             "api_sessions": int(live.date.nunique()), "prior_native_restored": saved is not None}
    if saved is not None and live.date.nunique() < FULL_WINDOW:
        native, audit["native_prefix"] = prepend(saved, live)
    dates = pd.DatetimeIndex(native.date.unique()).sort_values()
    native = native[native.date.isin(dates[-NATIVE_DAYS:])]
    audit["native_sessions"] = int(native.date.nunique())
    data = native
    audit["mode"] = "marketparquet"
    if audit["native_sessions"] < FULL_WINDOW:
        data, audit["legacy_prefix"] = prepend(clean(load_seed()), native)
        audit["mode"] = "cross_source_warmup"
        audit["seed_sha256"] = legacy.MANIFEST["sha256"]
    audit["sessions"] = int(data.date.nunique())
    return data, native, audit


def align_sessions(live, prices, today):
    """Allow one late vendor session, always labeled with its actual observation date."""
    completed = prices.loc[prices.index < today]
    if completed.empty or (today - completed.index[-1]).days > 5:
        raise RuntimeError("Index feed is stale or missing")
    expected = completed.index[-1]
    # The frozen scorer considers only sessions before today's NY date.
    live = live.loc[live.date < today]
    if live.empty or live.date.max() not in completed.index[-2:]:
        raise RuntimeError("Stock and index sessions not aligned, or stock feed over one session behind")
    asof = live.date.max()
    lag = int(asof < expected)
    status = {"index_session":str(expected.date()), "breadth_session":str(asof.date()),
              "lag_sessions":lag, "status":"waiting_for_stock_daily" if lag else "aligned"}
    if lag:
        print(f"::warning::Awaiting stock_daily for {expected.date()}. Latest complete inputs: {asof.date()}.")
    return live, completed.loc[:asof], status


def publish(stock, audit, baseline, out, aligned=None):
    # Never replace an unreadable ledger or backdate a live observation.
    old = json.loads(out.read_text(encoding="utf-8"))
    if old.get("version") != model.VERSION or not isinstance(old.get("history"), list):
        raise ValueError("Unexpected MASTER TOP ledger")
    if aligned is None:
        snapshot, breadth, prices = model.build_snapshot(stock, baseline_trigger=baseline)
        status = {"index_session":snapshot.asof, "breadth_session":snapshot.asof,
                  "lag_sessions":0, "status":"aligned"}
    else:
        price_input, status = aligned
        snapshot, breadth, prices = model.build_snapshot_from_prices(stock, baseline, price_input)
        if snapshot.asof != status["breadth_session"]:
            raise ValueError("Date mismatch in observation metadata")
    if snapshot.asof < old["latest"]["asof"]:
        raise ValueError("Refusing to regress the latest score")
    if not np.isfinite([snapshot.hl_balance, snapshot.hl_persistence,
                        snapshot.supplemental_route]).all():
        raise ValueError("Incomplete H/L observation")
    expected = prices.loc[:snapshot.asof].index[-min(FULL_WINDOW, len(breadth)):]
    if not np.array_equal(breadth.index[-len(expected):].values, expected.values):
        raise ValueError("Session gap or unexpected date in breadth inputs")
    last = breadth.iloc[-1]
    audit.update(eligible_stocks=int(last.hilo_eligible), total_stocks=int(last.issues),
                 coverage=round(float(last.hilo_eligible / last.issues), 6),
                 valid_hl_days=int(breadth.hl_balance.tail(20).count()))
    if audit["mode"] == "cross_source_warmup":
        snapshot.breadth_source += " + verified US_DAILY prefix (partial symbol coverage)"
        snapshot.research_status = "frozen formula, observed daily with mixed-source warmup, not certified full-universe PIT"
    # The old route may already have been observed before the new ledger began.
    observation = weighted.current_observation(snapshot, breadth, prices, audit, status)
    weighted.record(out.with_name(weighted.FILENAME), observation, status)
    if any(h["asof"] == snapshot.asof and h.get("recorded_at_utc") for h in old["history"]):
        if old.get("feed_status") != status:
            old["feed_status"] = status
            out.write_text(json.dumps(old, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        print("Keeping first recorded observation", snapshot.asof)
        return
    result = model.update_payload(snapshot, prices, out)
    result["feed_status"] = status
    result["latest"]["input_audit"] = audit
    row = next(r for r in result["history"] if r["asof"] == snapshot.asof and r.get("recorded_at_utc"))
    row.update(source_mode=audit["mode"], eligible_stocks=audit["eligible_stocks"],
               total_stocks=audit["total_stocks"])
    if audit["mode"] == "cross_source_warmup":
        row["record_type"] = "first_observed_cross_source_warmup"
    row["lag_sessions_at_recording"] = status["lag_sessions"]
    if status["lag_sessions"]:
        row["record_type"] = "first_observed_delayed_" + audit["mode"]
    encoded = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    breadth.tail(40).reset_index().to_csv(out.with_name("master_top_v218_breadth_tail.csv"), index=False)
    out.write_text(encoded + "\n", encoding="utf-8")
    print(json.dumps(result["latest"], indent=2))


def main():
    api_key = os.environ["MARKETPARQUET_API_KEY"].strip()
    if not api_key:
        raise RuntimeError("Missing market data credential")
    secret = os.getenv("MASTER_TOP_STATE_KEY", "").strip() or api_key
    state = Path(os.environ["MASTER_TOP_STATE_DIR"])
    state.mkdir(parents=True, exist_ok=True)
    previous = state / "previous.enc"
    saved = unseal(previous.read_bytes(), secret) if previous.exists() else None
    live = model.fetch_marketparquet_stock_history(api_key)
    today = pd.Timestamp(datetime.now(ZoneInfo("America/New_York")).date())
    live, prices, status = align_sessions(live, model.fetch_yahoo_close("^GSPC", years=6), today)
    stock, native, audit = prepare(live, saved)
    print("Source audit:", json.dumps(audit), flush=True)
    baseline = os.getenv("MASTER_TOP_BASELINE_TRIGGER", "").strip()
    out = Path(os.environ.get("MASTER_TOP_OUTPUT", "docs/data/master_top_v218.json"))
    publish(stock, audit, float(baseline) if baseline else None, out, (prices, status))
    (state / "native.enc").write_bytes(seal(native, pd.Timestamp(audit["api_first"]), secret))


if __name__ == "__main__":
    main()
