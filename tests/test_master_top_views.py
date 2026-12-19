import json
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import master_top_daily as daily
import master_top_views as views


def read(key):
    return json.loads((views.ROOT / ("master_top_"+key+".json")).read_text())


class TestViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = read('index_history')

    def test_archived_replay_and_rolling_periods(self):
        data = views.studies(self.history)
        self.assertEqual(len(data['groups']),47)
        self.assertEqual(sum(b-a+1 for a,b,_ in data['groups']),233)
        self.assertEqual(list(map(len,data["waves"])),[24,45,24])
        self.assertEqual(list(map(len,data["cycles"])),[9,12,10])
        self.assertEqual(len(data['records']),26)
        self.assertEqual([sum(e['first'] and e['level']==n for e in data['records'])
                          for n in views.LEVELS],[7,4,2])
        ref = next(z for z in data['records'] if z['day']=='2026-09-21')
        self.assertEqual([x['lead'] for x in ref['idx']],[11,11,-32])
        self.assertAlmostEqual(ref['idx'][0]['periods'][63]['ret'],-5.97,places=2)
        self.assertIsNone(data['records'][-1]['idx'][0]['periods'][63])
        self.assertEqual(data['summary'][0]['样本数'],42)

    def test_thresholds_use_only_past_and_present(self):
        s = [40,70,78,85,68,92,92,54,90]
        out = list(views.signals(s))
        for k in range(1,len(s)+1):
            self.assertEqual(list(views.signals(s[:k])),[z for z in out if z[0]<k])
        self.assertEqual([z[-1] for z in out if z[0]==5],[False,False,True])
        self.assertEqual([z[1] for z in out if z[0]==8 and z[-1]],[70,80,90])
        self.assertEqual(views.groups(s),[[1,6,5],[8,8,8]])

    def test_no_duplicate_then_new_close_partial_retry_and_date_mismatch(self):
        a,b=read('104545'),read('v218')
        tail=read('chart_forward')
        ts=datetime.now(timezone.utc)
        before=deepcopy(a)
        view=views.build(self.history,tail,a,b,ts)
        self.assertEqual(view,views.build(self.history,tail,a,b,ts))
        self.assertEqual(a,before)
        day=str((pd.Timestamp(a['latest']['asof'])+pd.offsets.BDay()).date())
        for model in [a,b]:
            model['latest']['asof']=day
            model['feed_status'].update(index_session=day,breadth_session=day)
            model['history'].append(dict(model['history'][-1],asof=day))
        a['history'][-1]['weighted_score']=a['latest']['weighted_score']=95
        tail.append([day,7200,None,51000,95,None,50,100,100])
        partial=views.build(self.history,tail,a,b,ts)
        self.assertEqual(view['ds'],partial['ds'])
        self.assertEqual(partial['daily']['asof'],day)
        self.assertEqual(partial['daily']['missingFrom'],day)
        tail[-1][2]=25000
        fresh=views.build(self.history,tail,a,b,ts)
        self.assertEqual(fresh['ds'][-1],day)
        self.assertEqual(fresh['daily']['levels'][-1]['above'],True)
        self.assertEqual(len(fresh['ds']),len(view['ds'])+1)
        b['latest']['asof']='2020-01-01'
        with self.assertRaises(ValueError):
            views.build(self.history,tail,a,b,ts)

    def test_gap_fill_truncates_inputs_at_each_session(self):
        dates=pd.to_datetime(['2026-12-18','2026-12-21','2026-12-22'])
        stock=pd.DataFrame(dict(date=dates))
        prices=pd.Series([1.,2.,3.],index=dates)
        calls=[]
        def prepare(data, saved):
            self.assertEqual(data.date.max(),saved.date.max())
            return data,data,{}
        def publish(data,audit,base,path,aligned):
            p,state=aligned
            self.assertEqual(p.index.max(),data.date.max())
            calls.append((str(data.date.max().date()),state['lag_sessions']))
        with tempfile.TemporaryDirectory() as folder, patch.object(daily,'prepare',prepare), patch.object(daily,'publish',publish):
            path=Path(folder)/'old.json'
            path.write_text(json.dumps({'latest':{'asof':'2026-12-18'}}))
            latest=dict(index_session='2026-12-22',lag_sessions=0)
            daily.publish_sessions(stock,stock,prices,latest,None,path)
            self.assertEqual(calls,[('2026-12-21',1),('2026-12-22',0)])
            with self.assertRaises(ValueError):
                daily.publish_sessions(stock.drop(index=1),stock,prices,latest,None,path)
