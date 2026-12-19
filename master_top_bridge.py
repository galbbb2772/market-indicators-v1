"""Price and identity alignment only. The scorer consumes unchanged daily closes."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import master_top_warmup as seed
import master_top_v218 as model
import master_top_104545 as weighted

VERSION = "verified-split-bridge-v2"
COLUMNS = ["date", "symbol", "close"]
MARK = r"-DELISTED(?:[-.]?\d+)?$"
PATCH = Path(__file__).with_name("master_top_seed_adjustments.json")


def adjust_old(old, patch):
    """Use *only* on the month-by-month verified immutable legacy seed."""
    if patch["source_sha256"] != seed.MANIFEST["sha256"] or len(old) != patch["rows"]:
        raise ValueError("Unexpected legacy adjustment base")
    old = old.sort_values(["date","symbol"]).reset_index(drop=True)
    event = pd.Series(1., index=old.index)
    rows, changes = zip(*patch["breaks"])
    if (len(rows) != len(set(rows)) or min(rows)<0 or max(rows)>=len(old)
            or not np.isfinite(changes).all() or min(changes)<=0):
        raise ValueError("Invalid adjustment step")
    # Refuse a misplaced event or double adjustment. An ex-date bar itself
    # is already on the new basis. Each earlier row uses later steps only.
    observed = old.close / old.groupby("symbol",sort=False).close.shift()
    raw = np.log(observed.iloc[list(rows)].to_numpy())
    residual = raw - np.log(changes)
    if not (np.isfinite(raw) & (abs(residual)<abs(raw)) &
            (abs(residual)<=np.log(2)+1e-10)).all():
        raise ValueError("Cannot verify split boundary on unmodified prices")
    event.iloc[list(rows)] = changes
    later = event.iloc[::-1].groupby(old.symbol.iloc[::-1],sort=False).cumprod()
    old["close"] = old.close * (later / event)
    return old


def aliases(old, live):
    """No fuzzy company matching. Do not combine two live series into one."""
    def index(values):
        codes = pd.Series(values.drop_duplicates().array, dtype="string")
        key = codes.str.replace(MARK,"",regex=True).str.replace(r"[-/]",".",regex=True)
        return pd.Series(codes.array,index=key)
    left, right = index(old.symbol), index(live.symbol)
    # Require one-to-one correspondence; price evidence is also required below.
    unique = lambda x: x.loc[~x.index.duplicated(keep=False)]
    pairs = pd.concat([unique(left).rename("old"),unique(right).rename("new")],axis=1).dropna()
    pairs = pairs[pairs.old != pairs.new]
    return dict(zip(pairs.old, pairs.new))


def extend(old, live, *, native=False):
    """Attach only bars older than the live source. Never splice inside it."""
    start, end = live.date.min(), live.date.max()
    if old.date.min() >= start:
        return live, {"added_sessions":0,"added_symbols":0}
    names = aliases(old,live)
    if names:
        old = old.copy()
        old["symbol"] = old.symbol.replace(names)
    prefix = old[old.date < start].sort_values(["symbol","date"])
    ov = old.loc[old.date.between(start,end,inclusive="left")].merge(
        live,on=["date","symbol"],suffixes=("_old","_live"),validate="one_to_one"
    ).sort_values(["symbol","date"])
    ov["ratio"] = ov.close_live / ov.close_old
    g = ov.groupby("symbol",sort=False)
    s = g.ratio.agg(["size","median","min","max"])
    s["err"] = np.maximum(1-s["min"]/s["median"],s["max"]/s["median"]-1)
    # Native archive retains its original, strict consistency rule.
    strict = (s["size"]>=10) & (s.err<=.005+1e-12)
    use = strict.copy()
    if not native:
        inlier = (ov.ratio/ov.symbol.map(s["median"])-1).abs() <= .005+1e-12
        hits = inlier.groupby(ov.symbol).sum()
        # Estimate one scale only. Demand independent agreement at both ends
        # and on a majority of dates. A large break is not a rounding error.
        front = g.head(10).groupby("symbol").ratio.median()
        back = g.tail(10).groupby("symbol").ratio.median()
        use |= ((hits>=10) & (hits*2>s["size"]) & (s.err<=.10)
                & ((front/s["median"]-1).abs()<=.005)
                & ((back/s["median"]-1).abs()<=.005))
        # For noisy closes, accept only when all three disjoint time blocks
        # independently confirm the same scale within 50 bp. Retain >=10
        # actual 50 bp anchors and require anchors throughout the overlap.
        block = (3*g.cumcount() // ov.symbol.map(s["size"])).astype(int)
        by = [ov.symbol,block]
        centers = ov.ratio.groupby(by).median().unstack().reindex(columns=[0,1,2])
        confirmed = inlier.groupby(by).sum().unstack().reindex(columns=[0,1,2])
        aligned = centers.div(s["median"],axis=0).sub(1).abs().le(.005).all(axis=1)
        noisy = ((hits>=10) & (s.err<=.10) & (s["size"]>=30)
                 & aligned & (confirmed>=2).all(axis=1))
        extra = noisy & ~use
        use |= noisy
        # Never cross a long inactive interval into a potentially reused code.
        old_end = prefix.groupby("symbol").date.max()
        live_begin = live.groupby("symbol").date.min()
        gap = (live_begin-old_end).dt.days
        last = prefix.groupby("symbol").close.last()
        first = live.loc[live.date.eq(live.symbol.map(live_begin))].set_index("symbol").close
        jump = first / (last*s["median"])
        boundary_ok = (gap.between(1,30) & jump.between(.5,2)).reindex(s.index,fill_value=False)
        use &= boundary_ok
    valid = s.loc[use,["median"]]
    pre = prefix.join(valid,on="symbol",how="inner")
    if pre.empty:
        raise ValueError("No validated price overlap for the missing prefix")
    if not native:
        # A stale ticker incarnation must not supply missing observations.
        split = pre.groupby("symbol").date.diff().dt.days.gt(30)
        reset = pre.loc[split].groupby("symbol").date.max()
        if len(reset):
            cut = pre.symbol.map(reset)
            pre = pre.loc[cut.isna() | (pre.date>=cut)].copy()
    pre["close"] = pre.close * pre["median"]
    out = pd.concat([pre[COLUMNS],live],ignore_index=True)
    audit = dict(overlap_sessions=int(ov.date.nunique()),matched_symbols=len(s),
                 accepted_symbols=len(valid),rejected_symbols=len(s)-len(valid),
                 added_sessions=int(pre.date.nunique()),added_symbols=int(pre.symbol.nunique()),
                 added_rows=len(pre),verified_aliases=int(valid.index.isin(list(names.values())).sum()),
                 robust_only=int((use&~strict).sum()))
    if not native:
        current = pd.Index(live.loc[live.date==end,"symbol"])
        common = s["size"].reindex(current,fill_value=0)
        full = out.groupby("symbol").size().reindex(current)>=253
        direct = live.groupby("symbol").size().reindex(current)>=253
        known = current.isin(valid.index) | ~current.isin(prefix.symbol.unique())
        needed = ~full
        audit["today"] = dict(
            native=int(direct.sum()),restored=int((full&~direct).sum()),
            aliases=int((full&~direct&current.isin(list(names.values()))).sum()),
            block_verified=int((full&~direct&current.isin(s.index[extra])).sum()),
            no_match=int((needed & common.eq(0)).sum()),
            short_overlap=int((needed & common.between(1,9)).sum()),
            quality=int((needed & common.ge(10) & ~known).sum()),
            short_history=int((needed & common.ge(10) & known).sum()))
    return out, audit


def summarize(breadth, row):
    x = breadth.tail(20)
    value = model.hl_persistence_score(x.hl_balance)
    parts = weighted.score_factors(row["factors"]["policy"],value,row["top_ratio"])
    return {"eligible":int(x.hilo_eligible.iloc[-1]),"highs":int(x.new_highs.iloc[-1]),
            "lows":int(x.new_lows.iloc[-1]),"hl":value,"score":parts["weighted_score"]}


def membership(stock, breadth, row):
    """The two exclusion replays are diagnostics. Neither is fed to the model."""
    b = breadth.tail(20)
    recent = stock.loc[stock.date.isin(b.index)]
    current = pd.Index(recent.loc[recent.date==b.index[-1],"symbol"])
    today = row["input_audit"].get("legacy_prefix",{}).get("today")
    if today:
        if (today["native"]+today["restored"]!=b.hilo_eligible.iloc[-1]
            or sum(today[k] for k in ("no_match","short_overlap","quality","short_history"))+
                b.hilo_eligible.iloc[-1]!=len(current)):
            raise ValueError("Coverage buckets do not reconcile")
    result = {"period_start":str(b.index[0].date()),"period_end":str(b.index[-1].date()),
              "unique_codes":int(recent.symbol.nunique())}
    for key, mask in [("marked",recent.symbol.str.contains(MARK,regex=True)),
                      ("absent_at_end",~recent.symbol.isin(current))]:
        names = recent.loc[mask,"symbol"].unique()
        subset = stock.loc[stock.symbol.isin(names)]
        fields = ["issues","hilo_eligible","new_highs","new_lows"]
        if len(subset):
            part = model.reconstruct_hilo(subset).reindex(b.index,fill_value=0)[fields]
        else:
            part = pd.DataFrame(0,index=b.index,columns=fields)
        other = b[fields] - part
        n = other.new_highs+other.new_lows
        other["hl_balance"] = (other.new_highs-other.new_lows)/n.where(n>0)
        comp = summarize(other,row) if other.hl_balance.count()>=15 else None
        result[key] = dict(codes=len(names),present_today=int(part.issues.iloc[-1]),
             eligible_today=int(part.hilo_eligible.iloc[-1]),eligible_codes=int((subset.groupby("symbol").size()>=253).sum()),
             eligible_days=int(part.hilo_eligible.sum()),highs=int(part.new_highs.sum()),lows=int(part.new_lows.sum()),
             score_without=comp["score"] if comp else None,
             effect=row["weighted_score"]-comp["score"] if comp else None)
    return result


def record_observation(path, row, status):
    """One explicit input migration. Keep both complete vintages, never double count."""
    if path.exists():
        ledger = json.loads(path.read_text())
        first = ledger["latest"]
        if (row["asof"]==first["asof"] and not first["input_audit"].get("bridge_version")
                and row["input_audit"].get("bridge_version")==VERSION):
            # Validate the original header and chronological ordering before revising.
            if (ledger["version"]!=weighted.VERSION or ledger["weights"]!=weighted.WEIGHTS
                    or ledger["reference_threshold"]!=weighted.REFERENCE
                    or ledger["history"][-1]["asof"]!=first["asof"]
                    or ledger["history"][-1]["weighted_score"]!=first["weighted_score"]):
                raise ValueError("Unexpected previous ledger")
            if (not np.isclose(row["top_ratio"],first["top_ratio"],rtol=0,atol=1e-10)
                    or not np.isclose(row["factors"]["policy"],first["factors"]["policy"],rtol=0,atol=1e-10)):
                raise ValueError("Other factors changed on the migration date")
            import tempfile
            with tempfile.TemporaryDirectory(dir=path.parent) as td:
                tmp = Path(td)/weighted.FILENAME
                weighted.record(tmp,row,status)
                revised = json.loads(tmp.read_text())
                ledger.setdefault("input_revisions",[]).append({
                    "reason":VERSION,"original":first,"original_row":ledger["history"][-1],
                    "original_feed":ledger["feed_status"],"replacement":row})
                ledger["latest"] = revised["latest"]
                ledger["history"][-1] = {**revised["history"][-1],"record_type":"recalculated_inputs"}
                ledger["feed_status"] = status
                tmp.write_text(json.dumps(ledger,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
                tmp.replace(path)
            return
    weighted.record(path,row,status)
