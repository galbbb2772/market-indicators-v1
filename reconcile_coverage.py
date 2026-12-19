"""Inspect availability, not scoring parameters. Never output individual records."""
import os
import json
import numpy as np
import pandas as pd
import master_top_v218 as m
import master_top_daily as d
import master_top_warmup as w
def emit(label, **data):
    print("PROFILE_"+label+" "+json.dumps(data,default=int),flush=True)
def profile():
    old=d.clean(w.load_seed())
    try:
        raw=m.fetch_marketparquet_stock_history(os.environ["MARKETPARQUET_API_KEY"].strip())
    except Exception as exc:
        raise RuntimeError(type(exc).__name__) from None
    live=d.clean(raw).sort_values(["symbol","date"])
    start,end=live.date.min(),live.date.max()
    dates=live.date.drop_duplicates().sort_values()
    last=live[live.date==end].set_index("symbol")
    now=last.index
    counts=live.groupby("symbol").size()
    allsym=counts.index
    tail=live[live.date.isin(dates.iloc[-20:])]
    flag=live.symbol.str.contains("DELIST",case=False,na=False)
    exitmark=live[flag]
    emit("native",start=str(start.date()),end=str(end.date()),sessions=len(dates),roster=len(now),total=len(allsym),
         delist_all=exitmark.symbol.nunique(),delist_last20=exitmark[exitmark.date.isin(dates.iloc[-20:])].symbol.nunique(),
         delist_end=exitmark[exitmark.date==end].symbol.nunique(),
         absent_end=tail.loc[~tail.symbol.isin(now),"symbol"].nunique(),absent_end_rows=(~tail.symbol.isin(now)).sum(),
         last20=tail.symbol.nunique(),longgaps=(live.groupby("symbol").date.diff().dt.days>30).sum(),
         last20_older_gaps=int((live.groupby("symbol").date.diff().dt.days>30).groupby(live.symbol).any().reindex(now).sum()))
    oldset=pd.Index(old.symbol.unique())
    missing=now.difference(oldset)
    norm=lambda index:index.str.replace(r"-DELISTED.*$","",regex=True).str.replace(r"[./\-_ ]","",regex=True)
    emit("symbols",no_match=len(missing),punctuation=int(norm(missing).isin(norm(oldset)).sum()),
         marked_possible=int(norm(exitmark.symbol.drop_duplicates().astype(str).str.upper()).isin(norm(oldset)).sum()),
         native_class=int(now.str.contains(r"[./\-_ ]").sum()),old_class=int(oldset.str.contains(r"[./\-_ ]").sum()),
         old_end=str(old.date.max().date()),old_tickers=len(oldset))
    ov=old.loc[old.date>=start].merge(live,on=["symbol","date"],suffixes=("_o","_n")).sort_values(["symbol","date"])
    ov["ratio"]=ov.close_n/ov.close_o
    stats=ov.groupby("symbol").ratio.agg(["size","median","min","max"])
    ov["dev"]=(ov.ratio/ov.symbol.map(stats["median"])-1).abs()
    s=stats[(stats["size"]>=10)&stats.index.isin(now)].copy()
    s["api"]=counts
    s["pre"]=old[old.date<start].groupby("symbol").size()
    s=s[(s.api+s.pre)>=253]
    s["first"]=ov.groupby("symbol").head(10).groupby("symbol").ratio.median()
    s["last"]=ov.groupby("symbol").tail(10).groupby("symbol").ratio.median()
    s["p50"]=ov.groupby("symbol").dev.median()
    s["p90"]=ov.groupby("symbol").dev.quantile(.90)
    s["near"]=(ov.dev<=.005).groupby(ov.symbol).sum()
    s["jump"]=ov.groupby("symbol").ratio.pct_change().abs().groupby(ov.symbol).max()
    s["drift"]=abs(s["first"]/s["last"]-1)
    s["d0"]=abs(s["median"]-1)
    s["maxd"]=np.maximum(s["max"]/s["median"]-1,1-s["min"]/s["median"])
    emit("scales",n=len(s),**{k:[round(float(v),5) for v in s[k].quantile([.5,.75,.9,.95,.99]).values] for k in ["p50","p90","d0","maxd","drift","jump"]},
         near_min10=(s.near>=10).sum(),large_scale=(s.d0>.1).sum(),mild=(s.maxd<.05).sum(),severe=(s.maxd>.10).sum())
    # Quality of the source near the seam. Count possible splits and holes, never fill.
    pre=old[old.date<start].sort_values(["symbol","date"])
    tailpre=pre.groupby("symbol").tail(22)
    jolts=tailpre.groupby("symbol").close.pct_change()
    jumps=(abs(np.log1p(jolts))>np.log(1.5)).groupby(tailpre.symbol).any()
    boundary=np.log(live.groupby("symbol").close.first()/(pre.groupby("symbol").close.last()*stats['median']))
    gap=(live.groupby("symbol").date.min()-pre.groupby("symbol").date.max()).dt.days
    emit("seam",near_split=jumps.reindex(s.index).sum(),big_boundary=(boundary.reindex(s.index).abs()>np.log(1.5)).sum(),
         inactive_gt_30=(gap.reindex(s.index)>30).sum(),first_full=(gap.reindex(s.index)==1).sum())
    # One disjoint holdout: two subperiod medians vs. the same stock in the middle.
    mid=ov[ov.date.isin(sorted(ov.date.unique())[20:40])].groupby("symbol").ratio.median()
    delta=(s["first"]/mid-1).abs().reindex(s.index)
    emit("hold",observed=delta.notna().sum(),over1pct=(delta>.01).sum(),over5pct=(delta>.05).sum(),over20pct=(delta>.2).sum())
if __name__=='__main__':profile()
