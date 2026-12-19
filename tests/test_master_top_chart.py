from copy import deepcopy
import pandas as pd
import master_top_chart_update as chart


def test_tail_preserves_history_and_retries_missing_closes():
    d = "2026-12-22"
    obs = dict(asof=d, weighted_score=45, factors=dict(policy=0, hl=100, top=0), sp500_close=7500)
    ledger = dict(version=chart.VERSION, weights=chart.WEIGHTS, latest=obs, history=[obs])
    before = deepcopy(ledger)
    def prices(symbol, years):
        if symbol == "^DJI":
            raise RuntimeError
        return pd.Series([1, 2, 3, 4], index=pd.to_datetime(["2026-12-18","2026-12-21",d,"2026-12-23"]))
    a = chart.merge(ledger, [], prices)
    assert a == [["2026-12-21",2.,2.,None,None,None,None,None,None],
                 [d,7500,3.,None,45,None,0,100,0]]
    b = chart.merge(ledger, a, lambda symbol,years: prices("^IXIC",years))
    assert b[0][3] == 2 and b[1][3] == 3 and b[0][4] is None
    assert chart.merge(ledger, deepcopy(b), prices) == b
    assert ledger == before
