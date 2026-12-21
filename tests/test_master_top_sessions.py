from datetime import datetime, timezone
from unittest.mock import patch
import unittest
import pandas as pd
import master_top_sessions as clock
import master_top_daily as daily
import master_top_v218 as model

class TestTime(unittest.TestCase):
    def test_calendar_new_york_clock(self):
        for utc,session in [
            ('2026-12-21 19:57','2026-12-18'),('2026-12-21 21:19','2026-12-18'),
            ('2026-12-21 21:20','2026-12-21'),('2026-12-21 23:30','2026-12-21'),
            ('2026-12-22 00:10','2026-12-21'),('2026-12-22 14:55','2026-12-21'),
            ('2026-12-24 18:21','2026-12-24'),('2026-12-25 23:00','2026-12-24'),
            ('2026-12-27 23:00','2026-12-24'),('2026-07-06 20:21','2026-07-06')]:
            stamp = pd.Timestamp(utc, tz='UTC')
            w=clock.release_window(stamp)
            self.assertEqual(w['target_session'],session)
            self.assertGreater(pd.Timestamp(w['next_check_utc']),stamp)
        self.assertEqual(clock.release_window(pd.Timestamp('2026-12-24 20:00Z'))['next_session'],'2026-12-28')

    def test_delayed_stock_or_index_no_fake_score(self):
        dates=pd.to_datetime(['2026-12-18','2026-12-21','2026-12-22'])
        stock=pd.DataFrame(dict(date=dates))
        px=pd.Series([1.,2.,3.],index=dates)
        w=dict(target_session='2026-12-21')
        for n,m,day,status in [(1,3,18,'waiting_for_stock_daily'),(3,1,18,'waiting_for_index'),(3,3,21,'aligned')]:
            with patch.object(model, "fetch_yahoo_close", return_value=px):
                rows,series,feed=daily.closed_inputs(stock.iloc[:n],px.iloc[:m],w)
            if status=="waiting_for_stock_daily":
                self.assertEqual(feed["pending_prices"],{"^GSPC":2.,"^IXIC":2.,"^DJI":2.})
            self.assertEqual(rows.date.max().day,day)
            self.assertEqual(series.index[-1].day,day)
            self.assertEqual(feed['status'],status)
            self.assertEqual(feed['target_session'],'2026-12-21')

    def test_both_scorers_accept_closed_monday_before_midnight(self):
        dates=pd.bdate_range(end='2026-12-21',periods=1450)
        stock=pd.DataFrame(dict(date=dates,symbol='A',close=range(1450,0,-1)))
        px=pd.Series(100.,index=dates)
        with patch.object(model,'datetime',wraps=datetime) as fake, patch.object(model,'fetch_dgs2',return_value=px), patch.object(clock,'release_window',return_value={'target_session':'2026-12-21'}):
            fake.now.return_value=datetime(2026,12,21,18,30,tzinfo=timezone.utc)
            snap,breadth,prices=model.build_snapshot_from_prices(stock,None,px)
            self.assertEqual(snap.asof,'2026-12-21')
            row=daily.weighted.current_observation(snap,breadth,prices,{},dict(breadth_session=snap.asof,lag_sessions=0))
            self.assertEqual(row['asof'],snap.asof)
