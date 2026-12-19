"""Daily, read-only analysis of the MASTER TOP ledgers. Never change a score."""
from datetime import datetime, timezone, date
from pathlib import Path
import json
import math
import os
import numpy as np

ROOT = Path(__file__).resolve().parent / "docs" / "data"
FILE = "master_top_views.json"
BASE = "2026-12-18"
LEVELS = (70, 80, 90)
NAMES = ("标普500", "纳斯达克综合", "道琼斯工业平均")
WEIGHTS = {"policy": .10, "hl": .45, "top": .45}


def signals(scores):
    """Yield crossings as soon as they are observed, before any outcome is computed."""
    prior, group, seen = None, 0, set()
    for i, value in enumerate(scores):
        if value >= 55 and (prior is None or prior < 55):
            group += 1
            seen.clear()
        for level in LEVELS:
            if prior is not None and prior < level <= value:
                yield i, level, group, level not in seen
                seen.add(level)
        prior = value


def groups(scores):
    result = []
    for i, value in enumerate(scores):
        if value >= 55:
            if not i or scores[i - 1] < 55:
                result.append([i, i, i])
            else:
                result[-1][1] = i
                if value > scores[result[-1][2]]:
                    result[-1][2] = i
    return result


def legs(prices, reset):
    peak = 0
    fall = low = None
    for i, price in enumerate(prices):
        if fall is None:
            if price >= prices[peak]:
                peak = i
            elif price <= .90 * prices[peak]:
                fall = low = i
        elif price < prices[low]:
            low = i
        elif price >= (prices[low] * 1.10 if reset else prices[peak]):
            yield peak, fall, low, i
            peak, fall = i, None
    if fall is not None:
        yield peak, fall, low, None


def audit(c, prices, scores, reset):
    prev, result = -1, []
    for p, fall, q, recovery in legs(prices, reset):
        late = next((i for i in range(p, q+1) if scores[i] >= 55), None)
        windows = {}
        for n in (21, 63, 126, 252):
            prior = range(max(0, p-n), p)
            hits = [i for i in prior if scores[i] >= 55]
            label = ("窗口不足" if p < n else "提前" if hits else "当日" if late == p
                     else "迟报" if late is not None else "全程无信号")
            windows[n] = dict(first=hits[0] if hits else None, last=hits[-1] if hits else None,
                              best=max(prior, key=scores.__getitem__, default=None),
                              afterLow=next((i for i in hits if i > prev), None), status=label)
        result.append(dict(c=c, num=len(result)+1, p=p, q=q, r=recovery, fall=fall,
                           dd=100*(prices[q]/prices[p]-1), late=late, prev=prev, windows=windows))
        prev = q
    return result


def summarize(closes, runs):
    out = []
    for name, prices in zip(NAMES, closes):
        size = len(prices)
        starts = np.array([a for a, _, _ in runs], dtype=int)
        for h in (21, 63, 126, 252):
            win = np.lib.stride_tricks.sliding_window_view(np.array(prices), h+1)
            draw = (win/np.maximum.accumulate(win, axis=1)).min(axis=1)-1
            for label, samples in (("四窗共同轮次", starts[starts+252 < size]),
                                   ("各窗完整轮次", starts[starts+h < size]),
                                   ("同区间全部起始日", np.arange(size-252))):
                out.append(dict(指数=name, 观察日=h, 起点=label, 样本数=len(samples),
                                回撤至少10的次数=int((draw[samples] <= -.10).sum()),
                                占比百分数=100*float((draw[samples] <= -.10).mean())))
    return out


def follow(i, prices, waves, dates):
    hit = next((r for r in waves if r['p']-63 <= i <= r['q']), None)
    path = [100*(v/prices[i]-1) for v in prices[i:i+64]]
    periods = {}
    for h in (5, 10, 21, 63):
        if len(path) <= h:
            periods[h] = None
            continue
        window = np.array(prices[i:i+h+1])
        low = min(path[1:h+1])
        periods[h] = dict(end=dates[i+h], ret=path[h], low=low, green=path[h]>=0, never=low>=0,
                          dd=100*float((window/np.maximum.accumulate(window)-1).min()))
    return dict(peak=dates[hit['p']] if hit else None, lead=hit['p']-i if hit else None,
                periods=periods, path=path, observedEnd=dates[i+len(path)-1])


def studies(rows):
    ds = [r[0] for r in rows]
    score = [r[4] for r in rows]
    closes = [[r[j] for r in rows] for j in range(1,4)]
    runs = groups(score)
    crossings = list(signals(score))
    waves = [audit(c, v, score, True) for c, v in enumerate(closes)]
    cycles = [audit(c, v, score, False) for c, v in enumerate(closes)]
    results = []
    for i, t, group, first in sorted(crossings, key=lambda x: (x[1],x[0])):
        results.append(dict(day=ds[i], level=t, group=group, first=first, score=score[i],
                            prevDay=ds[i-1], prev=score[i-1], available=min(len(ds)-i-1,63),
                            idx=[follow(i, v, waves[c], ds) for c, v in enumerate(closes)]))
    return dict(ds=ds, score=score, closes=closes, groups=runs, waves=waves, cycles=cycles,
                summary=summarize(closes, runs), records=results)


def build(history, tail, ledger, pb, now):
    last, legacy = ledger["latest"], pb["latest"]
    feed = ledger["feed_status"]
    asof = last["asof"]
    if (ledger["version"] != "MASTER-TOP-10-45-45" or ledger["weights"] != WEIGHTS
        or ledger["reference_threshold"] != 55 or pb["version"] != "MASTER-TOP-V2.1.8-FROZEN"
        or legacy["asof"] != asof or feed != pb["feed_status"] or feed["breadth_session"] != asof
        or ledger["history"][-1]["asof"] != asof or ledger["history"][-1]["weighted_score"] != last["weighted_score"]
        or pb["history"][-1]["asof"] != asof or len(history) != 6782 or history[-1][0] != BASE):
        raise ValueError("Expected two aligned, frozen ledgers")
    # Preserve the repaired historical replay. Use the unrounded live reference on its final day.
    rows = history + tail
    if rows[-1][0] != asof or any(a[0] >= b[0] for a,b in zip(rows, rows[1:])):
        raise ValueError("Dates repeated, skipped or regressing")
    recorded = {r['asof']:r['weighted_score'] for r in ledger["history"] if r['asof'] >= BASE}
    if list(recorded) != [r[0] for r in rows[len(history)-1:]]:
        raise ValueError("Cannot join the daily ledger to the index calendar")
    rows = [list(r) for r in rows]
    for r in rows:
        date.fromisoformat(r[0])
        if r[0] in recorded:
            if r[4] is None or abs(r[4]-recorded[r[0]]) > .000051:
                raise ValueError("Dashboard and ledger differ")
            r[4] = recorded[r[0]]
        if not 0 <= r[4] <= 100:
            raise ValueError("Invalid daily score")
    # Missing closes never shorten a return window or turn into zero. The signal still updates.
    stop = next((i for i,r in enumerate(rows) if any(
        not isinstance(p,(int,float)) or not math.isfinite(p) or p<=0 for p in r[1:4])),len(rows))
    if stop < len(history):
        raise ValueError("Historical prices incomplete")
    data = studies(rows[:stop])
    scores = [r[4] for r in rows]
    levels = []
    crosses = list(signals(scores))
    for t in (55, *LEVELS):
        hits = [(i, True) for i,x in enumerate(scores) if x>=55 and (not i or scores[i-1]<55)] if t==55 else [
            (i,first) for i,level,_,first in crosses if t==level]
        new = bool(hits and hits[-1][0] == len(rows)-1)
        state = ("首次达线" if hits[-1][1] else "再次上穿") if new else (
            "持续在线上" if scores[-1]>=t else "回落至线下" if scores[-2]>=t else "未达线")
        levels.append(dict(level=t,state=state,above=scores[-1]>=t,
                           last=rows[hits[-1][0]][0] if hits else None, firstCount=sum(f for _,f in hits)))
    data['daily'] = dict(asof=asof,checked=now.isoformat(timespec='seconds'),
        feed=feed,score=scores[-1],previous=scores[-2],levels=levels,
        pb=legacy['supplemental_route'],pbTriggered=legacy['route_triggered'],
        pbThreshold=legacy['route_threshold'], topGate=legacy['eligible_95'],hlGate=legacy['hl_gate_75'],
        coverage=last['input_audit']['coverage'], completeThrough=data['ds'][-1],
        missingFrom=rows[stop][0] if stop < len(rows) else None)
    # Last recorded values on the two tracks. Keep earlier reference rows separate from daily observations.
    live = {r["asof"]:r for r in ledger["history"]}
    data['daily']['recent'] = [
        dict(day=r['asof'], score=live[r['asof']]['weighted_score'],pb=r['route'],
             trigger=r['triggered'], kind=r.get('record_type'))
        for r in reversed(pb['history']) if r['asof'] in live and r.get('recorded_at_utc')][:30]
    return data


def generate(root=ROOT):
    def read(name):
        return json.loads((root/('master_top_'+name+'.json')).read_text(encoding='utf-8'))
    payload = build(read("index_history"), read("chart_forward"), read("104545"), read("v218"),
                    datetime.now(timezone.utc))
    file = root/FILE
    if file.exists() and json.loads(file.read_text())["daily"]["asof"] > payload["daily"]["asof"]:
        raise ValueError("Refusing to backdate dashboards")
    raw = json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    tmp = file.with_suffix('.tmp')
    tmp.write_text(raw+'\n', encoding='utf-8')
    tmp.replace(file)
    s=payload['daily']
    print("Daily views",s['asof'],s['score'],s['pb'],'analysis through',s['completeThrough'],
          len(payload['groups']),'runs',len(payload['records']),'crossings')
    if s['missingFrom']:
        print('::warning::Index confirmation pending from',s['missingFrom'])
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
            print('### MASTER TOP ·',s['asof'],file=f)
            print('10/45/45 %.2f · PB %.2f · 完整指数截至 %s'%(s['score'],s['pb'],s['completeThrough']),file=f)
            print('  /  '.join(str(x['level'])+' '+x['state'] for x in s['levels']),file=f)
            for name,slug in [('每日评分','v218'), ('55 分预警与漏报','events'), ('70/80/90 分达线','thresholds')]:
                print(f'[{name}](https://galbbb2772.github.io/market-indicators-v1/master-top-{slug}.html)  ',file=f)
    return payload


if __name__ == '__main__':
    generate()
