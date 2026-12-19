"""Single-date coverage reconciliation. Read-only, aggregate outputs only."""
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

import master_top_daily as daily
import master_top_104545 as weighted
import master_top_v218 as model
import master_top_warmup as seed

def emit(tag, data):
    print('SUMMARY_' + tag + ' ' + json.dumps(data, default=int, allow_nan=False), flush=True)

def score(hi, lo, ref):
    balance = (hi - lo) / (hi + lo)
    assert len(balance) == 20 and balance.notna().all()
    hl = model.hl_persistence_score(balance)
    total = weighted.score_factors(ref['factors']['policy'], hl, ref['top_ratio'])['weighted_score']
    return {'hl':hl, 'score':total, 'delta':total-ref['weighted_score'],
            'negative':int((balance < 0).sum()),'mean':float(balance.mean()),
            'highs20':int(hi.sum()),'lows20':int(lo.sum())}

def analyze(live, old):
    ref = json.loads(Path('docs/data/master_top_104545.json').read_text())['latest']
    assert ref['asof'] == '2026-12-17'
    start, end = pd.Timestamp(ref['input_audit']['api_first']), pd.Timestamp(ref['asof'])
    live = daily.clean(live.loc[live.date.between(start,end)]).sort_values(['symbol','date']).reset_index(drop=True)
    assert live.date.min()==start and live.date.max()==end and live.date.nunique()==250
    old = daily.clean(old)
    baseline, bridge = daily.prepend(old, live)
    emit('PREPEND',bridge)
    current = live.loc[live.date==end].set_index('symbol')
    assert len(current)==ref['input_audit']['total_stocks']
    pref = old.loc[old.date<start].copy()
    ov = old.loc[old.date.between(start,end,inclusive='left')].merge(live,on=['date','symbol'],
                 suffixes=('_old','_live'),validate='one_to_one')
    ov['ratio'] = ov.close_live / ov.close_old
    s = ov.groupby('symbol').ratio.agg(['size','median','min','max'])
    q = ov.ratio/ov.symbol.map(s['median'])
    bad = (q < 0.995) | (q > 1.005)
    s['bad'] = bad.groupby(ov.symbol).sum()
    s['dev'] = np.maximum(1 - s['min']/s['median'], s['max']/s['median'] - 1)
    good = (s['size']>=10) & (s.bad==0)
    assert int(good.sum())==bridge['accepted_symbols']
    sym = current.index
    def counts(table):
        return table.groupby('symbol').size().reindex(sym,fill_value=0)
    a = s.reindex(sym).fillna(0)
    a['api'] = counts(live)
    a['pre'] = counts(pref)
    a['old'] = counts(old)
    a['first'] = live.groupby('symbol').date.min().reindex(sym)
    a['joined'] = counts(baseline)
    enough = (a.api + a.pre >= 253)
    qualified = a.joined >= 253
    narrow = (a['size']>0) & (a['size']<10)
    mismatch = (a['size']>=10) & (a.bad>0)
    accepted = (a['size']>=10) & (a.bad==0)
    assert (qualified == (accepted & enough)).all()
    groups = {'counted':qualified,'ratio_fail':mismatch,'few_matches':narrow,
              'old_no_common_day':(a['size']==0)&(a.old>0),'no_old_symbol':a.old==0,
              'passed_short':accepted&~enough}
    assert sum(v.astype(int) for v in groups.values()).eq(1).all()
    for key,mask in groups.items():
        b = a.loc[mask]
        emit(key,{'n':len(b),'enough_combined':enough[mask].sum(),'all_api':(b.api==250).sum(),
             'first_after_old_end':(b['first']>old.date.max()).sum(),'no_prefix':(b.pre==0).sum(),
             'full_prefix':(b.pre==98).sum(),'under_3_prefix':(b.pre<3).sum(),
             'full_overlap':(b['size']==69).sum(),'price_under_5':(current.loc[mask,'close']<5).sum(),
             'median_close':float(current.loc[mask,'close'].median()) if len(b) else None})
    emit('short_history',{'no_prefix_and_after_start':(accepted & ~enough & (a.pre==0)&(a['first']>start)).sum(),
          'post_Aug_start':(accepted & ~enough & (a.pre<98)).sum(),
          'mismatch_enough_both_full':(mismatch & (a.api==250) & (a.pre==98)).sum()})
    rc = a[mismatch]
    emit('REJECTIONS',{'one':(rc.bad==1).sum(),'two_three':rc.bad.between(2,3).sum(),
          'four_plus':(rc.bad>=4).sum(),'all_but_5pct':(rc.bad<=.05*rc['size']).sum(),
          'max_dev_lte_1pct':(rc.dev<=.01).sum(),'max_dev_gt_10pct':(rc.dev>.1).sum(),
          'median_bad':float(rc.bad.median()),'median_dev':float(rc.dev.median()),
          'eligible_one':(mismatch & (a.bad==1) & enough).sum(),
          'full_api_and_enough':(mismatch & (a.api==250) & enough).sum(),
          'match_10_total':(a['size']>=10).sum(),'any_overlap':(a['size']>0).sum(),
          'enough_all':enough.sum(),'API250':(a.api==250).sum()})
    # Did one session by itself exclude many symbols? No names or prices are logged.
    fail = ov.loc[bad & ov.symbol.isin(rc.index)]
    single_day = fail[fail.symbol.isin(rc.index[rc.bad==1])]
    for tag,frame in [('bad_dates',fail),('single_dates',single_day)]:
        emit(tag,{str(d.date()):int(n) for d,n in frame.date.value_counts().head(4).items()})
    expected = pd.read_csv('docs/data/master_top_v218_breadth_tail.csv',parse_dates=['date']).set_index('date').tail(20)
    cases = {'strict':good,'one_bad_day':(s['size']>=10)&(s.bad<=1),
             '95pct':(s['size']>=10)&(s.bad<=.05*s['size']),
             'overlap_only':s['size']>=10}
    days = expected.index
    for name,mask in cases.items():
        if name=='strict':
            sample = baseline
        else:
            pre = pref.join(s.loc[mask,['median']],on='symbol',how='inner')
            pre['close'] = pre.close * pre['median']
            sample = pd.concat([pre[daily.COLUMNS],live],ignore_index=True)
        b = model.reconstruct_hilo(sample).tail(20)
        assert b.index.equals(days)
        metrics = score(b.new_highs,b.new_lows,ref)
        assert np.isclose(metrics['hl'],b.hl_persistence.iloc[-1])
        if name=='strict':
            for key in ('new_highs','new_lows','issues','hilo_eligible'):
                assert np.array_equal(b[key].values,expected[key].values), key
            assert np.isclose(metrics['delta'],0)
            assert qualified.sum()==b.hilo_eligible.iloc[-1]
        metrics.update(eligible=b.hilo_eligible.iloc[-1],issues=b.issues.iloc[-1],
                       highs=b.new_highs.iloc[-1],lows=b.new_lows.iloc[-1])
        emit(name,metrics)
        emit('daily_'+name,b[['issues','hilo_eligible','new_highs','new_lows']].to_numpy().tolist())
        del sample
    # Every native predecessor is inside the 252-lookback here. An excluded
    # stock cannot make a new high (low) unless it first clears that native high (low).
    g = live.groupby('symbol',sort=False)
    live['prior'] = g.cumcount()
    live['maxprev'] = g.close.cummax().groupby(live.symbol,sort=False).shift()
    live['minprev'] = g.close.cummin().groupby(live.symbol,sort=False).shift()
    z = live[live.date.isin(days)].copy()
    prev = z.prior + z.symbol.map(pref.groupby('symbol').size()).fillna(0)
    keep = z.symbol.isin(s.index[good]) & (prev>=252)
    assert np.array_equal(keep.groupby(z.date).sum().values,expected.hilo_eligible.values)
    cand_hi = (z.prior==0) | (z.close>=z.maxprev)
    cand_lo = (z.prior==0) | (z.close<=z.minprev)
    for label,mask in {'any':~keep,'matched':(~keep)&(prev>=252)&z.symbol.isin(s.index[s['size']>=10])}.items():
        extra_h = (mask & cand_hi).groupby(z.date).sum()
        extra_l = (mask & cand_lo).groupby(z.date).sum()
        emit('envelope_'+label,{'max_extra_highs':extra_h.iloc[-1],'max_extra_lows':extra_l.iloc[-1],
             'low':score(expected.new_highs+extra_h,expected.new_lows,ref),
             'high':score(expected.new_highs,expected.new_lows+extra_l,ref)})
        emit('candidates_'+label,list(zip(extra_h.tolist(),extra_l.tolist())))

if __name__=='__main__':
    old = seed.load_seed()
    try:
        live = model.fetch_marketparquet_stock_history(os.environ['MARKETPARQUET_API_KEY'].strip())
    except Exception as exc:
        raise RuntimeError('Market source unavailable: '+type(exc).__name__) from None
    analyze(live,old)
