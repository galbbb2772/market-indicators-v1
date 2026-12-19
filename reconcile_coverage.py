"""One-off fixed-date QA; do not publish market data or alter the daily ledger."""
from pathlib import Path
import os, json, tempfile
import numpy as np
import pandas as pd
import master_top_daily as d
import master_top_bridge as bridge
import master_top_v218 as m
import master_top_104545 as w

def emit(key,value):
    print('QA_'+key+' '+json.dumps(value,default=int,allow_nan=False),flush=True)

path=Path("docs/data")/w.FILENAME
original=json.loads(path.read_text())
ref=original["latest"]
try:
    live=m.fetch_marketparquet_stock_history(os.environ['MARKETPARQUET_API_KEY'].strip())
except Exception as exc:
    raise RuntimeError(type(exc).__name__) from None
live=live[live.date.between(pd.Timestamp(ref["input_audit"]["api_first"]),pd.Timestamp(ref["asof"]))]
stock,native,audit=d.prepare(live)
emit('bridge',audit)
assert stock.date.max()==live.date.max() and not stock.duplicated(['symbol','date']).any()
assert len(native)==len(live)
assert stock.loc[stock.date>=live.date.min(),'close'].to_list()==live.close.to_list()
b=m.reconstruct_hilo(stock)
row=bridge.summarize(b,ref)
emit("model",row)
membership=bridge.membership(stock,b,dict(ref,weighted_score=row['score'],input_audit=audit))
emit('membership',membership)
# Hold back all observed middle dates to check that the price scales travel.
old=bridge.adjust_old(d.clean(d.legacy.load_seed()),json.loads(bridge.PATCH.read_text()))
names=bridge.aliases(old,native)
old['symbol']=old.symbol.replace(names)
ov=old[old.date>=native.date.min()].merge(native,on=['symbol','date'],suffixes=('_a','_b'))
ov['scale']=ov.close_b/ov.close_a
dates=sorted(ov.date.unique())
mid=dates[len(dates)//3:2*len(dates)//3]
middle=ov.date.isin(mid)
hold_old=old[~old.date.isin(mid)]
test,_=bridge.extend(hold_old,native)
pre_ids=test.loc[test.date<native.date.min(),'symbol'].unique()
q=ov[ov.symbol.isin(pre_ids)]
cal=q.loc[~q.date.isin(mid)].groupby('symbol').scale.median()
test=q.loc[q.date.isin(mid)].groupby('symbol').scale.median()
err=(test/cal-1).abs().dropna()
emit("holdout",dict(verified=len(err),under50bp=int((err<=.005).sum()),under100bp=int((err<=.01).sum()),p95=float(err.quantile(.95))))
del ov,old,q,test,hold_old
for mult in [.995,1.005]:
    trial=stock.copy()
    trial.loc[trial.date<live.date.min(),'close']*=mult
    changed=m.reconstruct_hilo(trial)
    emit("scale"+str(mult),bridge.summarize(changed,ref))
# The aggregate comparison must agree with full independent exclude-and-rerun.
remaining=stock[~stock.symbol.str.contains(bridge.MARK)]
v=bridge.summarize(m.reconstruct_hilo(remaining),ref)
assert np.isclose(v["score"],membership["marked"]["score_without"])
with tempfile.TemporaryDirectory() as td:
    copy=Path(td)/path.name
    copy.write_bytes(path.read_bytes())
    out={**ref,**w.score_factors(ref['factors']['policy'],row['hl'],ref['top_ratio']),
         'input_audit':dict(audit,eligible_stocks=row['eligible'],total_stocks=int(b.issues.iloc[-1]))}
    bridge.record_observation(copy,out,original['feed_status'])
    after=copy.read_bytes()
    bridge.record_observation(copy,out,original['feed_status'])
    assert copy.read_bytes()==after
    assert json.loads(after)['input_revisions'][0]['original']==ref
    assert json.loads(path.read_bytes())==original
    assert json.loads(after)["latest"]["weighted_score"]==row["score"]
emit('checks','ok')
