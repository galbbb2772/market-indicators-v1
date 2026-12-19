"""Input QA. All prices and identifiers in these tests are artificial."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import master_top_v218 as model
import master_top_bridge as link
import master_top_daily as daily
import master_top_104545 as weighted


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range("2022-01-04",periods=320)
        self.source = pd.DataFrame({"symbol":"A","date":self.days,
                                    "close":np.arange(1,321,dtype=float)})
        self.old = self.source.iloc[:139].copy()
        self.live = self.source.iloc[70:].copy()
        self.old.close *= 2

    def test_recover_outliers_preserve_native(self):
        self.old.loc[[72,83,100,128],"close"] *= 1.02
        a,native,u = daily.prepare(self.live,load_seed=lambda:self.old)
        assert u["legacy_prefix"]["robust_only"]==1
        assert u["legacy_prefix"]["today"]["restored"]==1
        pd.testing.assert_frame_equal(a.iloc[-250:].reset_index(drop=True),daily.clean(self.live).reset_index(drop=True))
        assert np.array_equal(a.close,self.source.close)
        assert native.date.min()==self.days[70]

    def test_stop_gross_breaks_and_scale_drift(self):
        for ix,adj in [(100,2.0),(slice(70,85),1.03),(slice(96,139),1.02)]:
            bad = self.old.copy()
            bad.loc[ix,"close"] *= adj
            with self.assertRaisesRegex(ValueError,"validated price"):
                daily.prepare(self.live,load_seed=lambda:bad)

    def test_multiple_actions_old_only_retain_event_date(self):
        bars = pd.DataFrame({"date":self.days[:5],"symbol":"X","close":[100.,50.,55.,550.,560.]})
        steps = dict(source_sha256=link.seed.MANIFEST["sha256"],rows=5,
                     breaks=[[1,.5],[3,10.]])
        a = link.adjust_old(bars.iloc[::-1],steps)
        assert a.close.tolist()==[500.,500.,550.,550.,560.]
        with self.assertRaises(ValueError):
            link.adjust_old(a,steps)
        with self.assertRaises(ValueError):
            link.adjust_old(bars,dict(steps,source_sha256="other"))

    def test_delisted_alias_and_ambiguous_reuse(self):
        before = self.old.assign(symbol="X.A")
        after = self.live.assign(symbol="X-A-DELISTED")
        a,_,u = daily.prepare(after,load_seed=lambda:before)
        assert set(a.symbol)=={"X-A-DELISTED"}
        assert u["legacy_prefix"]["today"]["aliases"]==1
        other = pd.concat([after, self.live.assign(symbol="X-A")])
        assert link.aliases(before,other)=={}
        # A reused symbol after a long break does not inherit a missing prefix.
        with self.assertRaisesRegex(ValueError,"validated price"):
            daily.prepare(self.live,load_seed=lambda:self.old.drop(index=range(30,70)))

    def test_no_survivor_filter_no_forward_fill(self):
        survivor = self.source.copy()
        gone = self.source.iloc[:-5].assign(symbol="B-DELISTED",close=np.arange(315,0,-1,dtype=float))
        stock = daily.clean(pd.concat([survivor,gone],ignore_index=True))
        b = model.reconstruct_hilo(stock)
        assert int(b.iloc[-1].issues)==1 and int(b.iloc[-6].issues)==2
        assert b.new_lows.tail(20).sum()==15 and b.new_lows.tail(5).sum()==0
        row = dict(weighted.score_factors(20.,b.hl_persistence.iloc[-1],.9),top_ratio=.9,input_audit={})
        q = link.membership(stock,b,row)
        for group in ("marked","absent_at_end"):
            assert q[group]["codes"]==1 and q[group]["present_today"]==0
            assert q[group]["lows"]==15 and q[group]["eligible_days"]==15
            assert q[group]["score_without"]==2.

    def test_exclusions_are_disjoint_and_complete(self):
        mixed = pd.concat([self.live, self.live.assign(symbol="MISSING"),
                           self.live.assign(symbol="ONLY_FIVE"),
                           self.live.assign(symbol="NO_PREFIX")],ignore_index=True)
        seed = pd.concat([self.old, self.old.iloc[70:75].assign(symbol="ONLY_FIVE"),
                          self.old.iloc[70:].assign(symbol="NO_PREFIX")],ignore_index=True)
        stock,_,audit=daily.prepare(mixed,load_seed=lambda:seed)
        b=model.reconstruct_hilo(stock)
        row=dict(weighted.score_factors(20.,b.hl_persistence.iloc[-1],.9),top_ratio=.9,input_audit=audit)
        link.membership(stock,b,row)
        q=audit["legacy_prefix"]["today"]
        assert [q[k] for k in ("no_match","short_overlap","quality","short_history","restored")]==[1,1,0,1,1]

    def test_single_vintage_revision_and_next_day(self):
        status = {"status":"aligned","lag_sessions":0}
        old = dict(asof="2026-10-01",**weighted.score_factors(20.,60.,.9),top_ratio=.9,
                   input_audit={"mode":"cross_source_warmup","total_stocks":4,"eligible_stocks":2},
                   recorded_at_utc="2026-10-02T00:00:00Z",lag_sessions_at_recording=0)
        row = dict(old,**weighted.score_factors(20.,80.,.9),
                   input_audit=dict(old["input_audit"],bridge_version=link.VERSION,eligible_stocks=3))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/weighted.FILENAME
            weighted.record(p,old,status)
            link.record_observation(p,row,status)
            updated = p.read_bytes()
            link.record_observation(p,dict(row,weighted_score=0),status)
            assert p.read_bytes()==updated
            link.record_observation(p,dict(row,asof="2026-10-02"),status)
            obj=json.loads(p.read_text())
            assert [r["weighted_score"] for r in obj["history"]]==[38.,38.]
            assert len(obj["input_revisions"])==1
            assert obj["input_revisions"][0]["original"]==old
            assert obj["input_revisions"][0]["replacement"]==row
