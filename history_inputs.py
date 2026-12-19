"""Read-only historical research. Output only daily aggregate counts and index inputs."""
import sys, json, subprocess, os, hashlib, tempfile, gzip, base64
from pathlib import Path
import pandas as pd
import numpy as np
import duckdb
import master_top_v218 as m
import master_top_bridge as bridge
import master_top_daily as d
import master_top_warmup as w

def emit(name, data):
    csv=data.to_csv(index=True,float_format="%.10g",lineterminator="\n").encode()
    print("SCOPE",name,len(data),data.index.min(),data.index.max(),hashlib.sha256(csv).hexdigest(),flush=True)
    # No single-security records, inputs, credentials or signed URLs in the log.
    enc=base64.b64encode(gzip.compress(csv)).decode()
    for k in range(0,len(enc),4096):
        print("DAILY",name,k,enc[k:k+4096],flush=True)
def price(t,years):
    return m.fetch_yahoo_close(t,years=years).loc[:"2026-12-18"]
def indicators():
    index=price("^GSPC",34)
    ratio=index/index.rolling(1260).max()
    ar=json.loads(m.DGS2_ARCHIVE.read_text())
    y=pd.DataFrame(ar["series"]["DGS2"],columns=["date","value"]).set_index("date").value
    y.index=pd.to_datetime(y.index)
    print("official",ar["series_transport"]["DGS2"],y.index.min(),y.index.max())
    if y.index.min()>pd.Timestamp("1999-06-01"):
        try: y=m._fetch_dgs2_csv()
        except Exception: pass
    k=index.loc["2000":].index
    def asof(n):
        return y.reindex(k-pd.DateOffset(months=n),method="ffill").astype(float).values
    t0,t1,t6=asof(0),asof(1),asof(6)
    result=pd.DataFrame({"SP500":index.loc[k],"top_ratio":ratio.loc[k],"rate":t0,"one":t1,"six":t6},index=k)
    result.index.name="date"
    for yy,df in result.groupby(result.index.year):
        emit("macro"+str(yy),df)
    for sym,name in [("^IXIC","NASDAQ_COMPOSITE"),("^DJI","DJIA")]:
        x=price(sym,3).rename(name).to_frame()
        x.index.name="date"
        emit(name,x.loc["2025":])
def counts(b):
    return b[["issues","hilo_eligible","new_highs","new_lows"]]
def sql_counts(db,sql,cal):
    db.register("calendar",pd.DataFrame({"day":cal.date}))
    q="""WITH raw AS ("""+sql+"""),
    u AS (SELECT a.symbol,a.d,a.c FROM raw a INNER JOIN calendar b ON a.d=b.day
       WHERE a.c>0 AND isfinite(a.c) AND a.symbol IS NOT NULL AND a.symbol<>''),
    z AS (SELECT d,c,count(*) OVER win n, max(c) OVER win hi,min(c) OVER win lo
       FROM u WINDOW win AS (PARTITION BY symbol ORDER BY d ROWS BETWEEN 252 PRECEDING AND 1 PRECEDING))
    SELECT d AS date, count(*) AS issues,count(*) FILTER(n=252) AS hilo_eligible,
       count(*) FILTER(n=252 AND c>=hi) AS new_highs,count(*) FILTER(n=252 AND c<=lo) AS new_lows
       FROM z GROUP BY d ORDER BY d"""
    t=db.execute(q).df().set_index("date")
    return t
def wiki():
    import kagglehub
    root=Path(kagglehub.dataset_download("marketneutral/quandl-wiki-prices-us-equites"))
    p=next(root.rglob("WIKI_PRICES.csv"))
    with p.open("rb") as file:
        assert hashlib.file_digest(file,"sha256").hexdigest()=="ca7fb174c7948db85638917d25ff65d438e27d5cb23675da784c54db01e3d003"
    cal=price("^GSPC",32).index
    with duckdb.connect(config={"threads":3,"memory_limit":"6GB"}) as db:
        sql=f"""SELECT trim(ticker) AS symbol,cast(date AS DATE) AS d,try_cast(adj_close AS DOUBLE) AS c FROM read_csv_auto('{p}',header=true,all_varchar=true) WHERE date>='1997-01-01' AND date<='2018-03-27'"""
        x=sql_counts(db,sql,cal).loc["1999-10":]
    for yy,df in x.groupby(x.index.year):emit("W"+str(yy),df)
def get_month(mo,folder=None):
    # Match the original regular-hours last print, rejecting duplicate closes.
    with tempfile.TemporaryDirectory() as td:
        f=Path(td)/"minute.parquet"
        url="https://huggingface.co/datasets/mito0o852/OHLCV-1m/resolve/main/data/ohlcv_"+mo+".parquet"
        subprocess.run(["curl","--fail","--silent","--show-error","--location","--retry","2","--retry-all-errors","--max-time","200","-o",str(f),url],check=True)
        with duckdb.connect(config={"threads":3,"memory_limit":"4GB"}) as db:
            db.execute("SET TimeZone='UTC'")
            a=db.execute("""WITH data AS (
                 SELECT ticker::VARCHAR AS symbol,"timestamp" AS ts,
                 timezone('America/New_York',"timestamp"::TIMESTAMPTZ) AS ny,close::DOUBLE AS c
                 FROM read_parquet(?) WHERE ticker IS NOT NULL)
                 SELECT ny::DATE AS date,symbol,arg_max(c,ts) AS close
                 FROM data WHERE ny::TIME >= TIME '09:30' AND ny::TIME < TIME '16:00'
                 GROUP BY 1,2 ORDER BY 1,2""",[str(f)]).df()
    a=a[(a.close>0)&(a.symbol!="")].copy()
    assert not a.empty
    digest=hashlib.sha256(a.to_csv(index=False,float_format="%.8f",lineterminator="\n").encode()).hexdigest()
    print("OBS",mo,len(a),digest,flush=True)
    if mo>="2025-01" and mo<="2025-07":
        assert digest==json.loads(Path("history_extra.json").read_text())["months"][mo]
    if folder:
        with duckdb.connect() as db:
            db.register('bars',a)
            db.execute(f"COPY bars TO '{folder}/{mo}.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)")
        return
    return a
def early():
    cal=price("^GSPC",12).index
    with tempfile.TemporaryDirectory() as td:
        for mo in pd.period_range("2017-01","2020-01",freq="M"):
            get_month(str(mo),td)
            if str(mo) in ("2018-12","2020-01"):
                with duckdb.connect(config={"threads":3,"memory_limit":"5GB"}) as db:
                    b=sql_counts(db,f"SELECT symbol,date AS d,close AS c FROM read_parquet('{td}/*.parquet')",cal)
                    emit("early"+str(mo),b.loc["2018-01-01":])
def live():
    try:
        inp=m.fetch_marketparquet_stock_history(os.environ["MARKETPARQUET_API_KEY"].strip())
    except Exception as exc:
        raise RuntimeError(type(exc).__name__) from None
    native=d.clean(inp[inp.date.between("2025-12-19","2026-12-18")])
    assert native.date.nunique()==251
    old=bridge.adjust_old(d.clean(w.load_seed()),json.loads(bridge.PATCH.read_text()))
    base,audit=bridge.extend(old,native)
    print("INPUT",audit)
    emit("native",counts(m.reconstruct_hilo(base)))
    # Extra pre-August bars for the early part of 2026. New-source observations
    # remain untouched, and overlap calibration uses only Dec 19 to Mar 31.
    extra=d.clean(pd.concat([get_month(str(mo)) for mo in pd.period_range("2025-01","2025-07",freq="M")],ignore_index=True))
    patchpath=Path("history_extra.json")
    extended=bridge.adjust_old(pd.concat([extra,d.clean(w.load_seed())],ignore_index=True),json.loads(patchpath.read_text()))
    assert np.allclose(extended.close.iloc[-len(old):].values,old.close.values,rtol=1e-10,atol=1e-10)
    combo,audit=bridge.extend(extended,native)
    print("EXTENDED",audit)
    emit("extended",counts(m.reconstruct_hilo(combo)).loc["2026-01":])
def rates():
    from fred_api_bridge import fetch_fred_api
    q=fetch_fred_api(["DGS2"],observation_start="1999-01-01",timeout=55)
    if "DGS2" not in q:raise ValueError("Official rate archive unavailable")
    y=q["DGS2"].loc[:"2026-12-18"].rename("rate").to_frame()
    y.index.name="date"
    for yr,df in y.groupby(y.index.year):emit("rate"+str(yr),df)
if __name__=="__main__":
    {"wiki":wiki,"rates":rates,"early":early,"live":live,"indicators":indicators}[sys.argv[1]]()
