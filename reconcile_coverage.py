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
    assert path.read_bytes()==Path('docs/data/master_top_104545.json').read_bytes()
emit('checks','ok')
