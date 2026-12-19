"""Regression checks for the input adapter. No network or model substitution."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from cryptography.exceptions import InvalidTag

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import master_top_daily as daily
import master_top_v218 as model


class TestWarmup(unittest.TestCase):
    def setUp(self):
        self.dates = pd.bdate_range("2017-01-02", periods=1600)
        self.days = self.dates[-340:]
        self.raw = pd.DataFrame({"date": self.days, "symbol": "NA",
                                 "close": np.arange(500,160,-1,dtype=float)})
        self.old = self.raw.iloc[:170].copy()
        self.old["close"] *= 2
        self.live = self.raw.iloc[70:321].copy()

    def test_restores_original_hilo_without_changing_api_prices(self):
        merged, native, audit = daily.prepare(self.live, load_seed=lambda: self.old)
        assert audit["api_sessions"] == 251 and audit["sessions"] == 321
        assert native.date.min() == self.live.date.min()
        assert audit["legacy_prefix"]["added_sessions"] == 70
        assert not merged.duplicated(["date","symbol"]).any()
        assert merged.sort_values("date").close.tolist() == self.raw.iloc[:321].close.tolist()
        pd.testing.assert_frame_equal(model.reconstruct_hilo(merged).tail(20),
                                      model.reconstruct_hilo(self.raw.iloc[:321]).tail(20))

    def test_rejects_changing_scale_duplicate_or_too_little_overlap(self):
        bad = self.old.copy()
        bad.loc[91, "close"] *= 2
        for frame in [bad, pd.concat([self.old,self.old]), self.old.iloc[:79]]:
            with self.assertRaises(ValueError):
                daily.prepare(self.live, load_seed=lambda: frame)

    def test_rolling_native_retention_and_encrypted_round_trip(self):
        secret = os.urandom(32).hex()
        previous = None
        # A rolling 251-day API eventually has a full native scoring window.
        for offset in [0,1,9,20,21,47,75,89]:
            api = self.raw.iloc[offset:offset+251]
            merged, native, audit = daily.prepare(api, previous, lambda: self.old)
            buf = daily.seal(native, api.date.min(), secret)
            previous = daily.unseal(buf, secret)
            with self.assertRaises(InvalidTag):
                daily.unseal(buf[:-1]+bytes([buf[-1]^1]), secret)
            assert audit["mode"] == ("cross_source_warmup" if offset < 21 else "marketparquet")
            assert (previous.symbol == "NA").all()
            assert native.date.nunique() == min(offset+251,320)
            assert not native.duplicated(["date","symbol"]).any()
            assert merged.date.max() == api.date.max()

    def test_real_scorer_idempotence_stale_and_gap_checks(self):
        idx = self.dates[:-19]
        # Index near its high, rising rates and falling stocks exercise a nonzero signal.
        price = pd.Series(100.0, index=idx)
        rates = pd.Series(2.0, index=idx)
        rates.iloc[-1] = 3.0
        data, _, audit = daily.prepare(self.live, load_seed=lambda: self.old)
        with tempfile.TemporaryDirectory() as tmp, patch.object(model, "fetch_yahoo_close", return_value=price), patch.object(model, "fetch_dgs2", return_value=rates):
            out = Path(tmp) / "ledger.json"
            out.write_text(json.dumps({"version":model.VERSION, "history":[], "latest":{"asof":"2010-01-01"}}))
            daily.publish(data,audit,None,out)
            saved = out.read_bytes()
            payload = json.loads(saved)
            assert payload["latest"]["supplemental_route"] == 100
            assert payload["latest"]["input_audit"]["eligible_stocks"] == 1
            assert payload["history"][0]["record_type"] == "first_observed_cross_source_warmup"
            daily.publish(data,audit,None,out)
            assert out.read_bytes() == saved
            weighted_path = out.with_name(daily.weighted.FILENAME)
            weighted = json.loads(weighted_path.read_text())
            assert weighted["latest"]["weighted_score"] == 100 and len(weighted["history"]) == 1
            weighted_path.unlink()  # migration: old route already has today's score
            daily.publish(data,audit,None,out)
            assert json.loads(weighted_path.read_text())["latest"]["weighted_score"] == 100
            assert out.read_bytes() == saved
            with self.assertRaisesRegex(RuntimeError,"not aligned"):
                daily.publish(data[data.date < idx[-1]],audit,None,out)
            with self.assertRaisesRegex(ValueError,"Session gap"):
                daily.publish(data[data.date != idx[-60]],audit,None,out)
            assert out.read_bytes() == saved

    def test_delayed_vendor_is_explicit_and_newer_prices_cannot_leak(self):
        api = self.live
        today = self.dates[-18]
        price = pd.Series(100.0,index=self.dates)
        price.loc[self.dates[-19]] = 1000.0
        with self.assertRaisesRegex(RuntimeError, "not aligned"):
            daily.align_sessions(api.iloc[:-1],price,today)
        data, observed, status = daily.align_sessions(api,price,today)
        assert status["lag_sessions"] == 1
        assert observed.index[-1] == api.date.max()
        assert observed.iloc[-1] == 100.0
        assert status["index_session"] == str(self.dates[-19].date())
        merged, _, audit = daily.prepare(data,load_seed=lambda:self.old)
        rates = pd.Series(2.0, index=self.dates)
        with tempfile.TemporaryDirectory() as tmp, patch.object(model,"fetch_dgs2",return_value=rates):
            out = Path(tmp)/"scores.json"
            out.write_text(json.dumps({"version":model.VERSION,"history":[],"latest":{"asof":"2000-01-01"}}))
            daily.publish(merged, audit, None, out, (observed,status))
            log = json.loads(out.read_text())
            assert log["latest"]["asof"] == str(api.date.max().date())
            assert log["latest"]["price_60m_high"] == 100.0
            assert log["feed_status"]["status"] == "waiting_for_stock_daily"
            assert log["history"][0]["lag_sessions_at_recording"] == 1
            data, observed, status = daily.align_sessions(self.raw.iloc[71:322],price,today)
            assert status["lag_sessions"] == 0
            merged, _, audit = daily.prepare(data,load_seed=lambda:self.old)
            daily.publish(merged, audit, None, out, (observed,status))
            final = json.loads(out.read_text())
            assert final["feed_status"]["status"] == "aligned"
            assert len(final["history"]) == 2 and final["history"][0] == log["history"][0]
            weighted = json.loads(out.with_name(daily.weighted.FILENAME).read_text())
            assert [v["lag_sessions_at_recording"] for v in weighted["history"]] == [1,0]
            assert weighted["history"][1]["weighted_score"] == 90
            assert final["latest"]["supplemental_route"] == 0

    def test_official_dgs2_backup_preserves_units_and_rejects_proxies(self):
        archive = {"schema":"FRED-CANONICAL-V1","series_transport":{"DGS2":"fred_api"},
                   "series":{"DGS2":[["2026-06-17",4.2],["2026-11-17",4.8],["2026-12-17",4.81]]}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(model, "_fetch_dgs2_csv", side_effect=model.requests.HTTPError("403")):
            path = Path(tmp) / "fred.json"
            path.write_text(json.dumps(archive))
            with patch.object(model, "DGS2_ARCHIVE", path):
                rates = model.fetch_dgs2()
                assert rates.tolist() == [4.2,4.8,4.81]
                assert rates.attrs["source"] == "FRED DGS2 official API archive"
                archive["series_transport"]["DGS2"] = "proxy"
                path.write_text(json.dumps(archive))
                with self.assertRaisesRegex(ValueError,"provenance"):
                    model.fetch_dgs2()
