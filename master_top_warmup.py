"""Restore only the verified MASTER TOP seed. No market credentials needed."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

import pandas as pd

MANIFEST = json.loads(Path(__file__).with_name("master_top_warmup_manifest.json").read_text())
SEED = Path(os.environ.get("MASTER_TOP_WARMUP_PATH", MANIFEST["source"]))


def verify(frame):
    df = frame[["date", "symbol", "close"]].copy()
    df["date"] = pd.to_datetime(df.date).dt.strftime("%Y-%m-%d")
    df = df.sort_values(["date", "symbol"])
    actual = {}
    for month, g in df.groupby(df.date.str[:7]):
        buf = g.to_csv(index=False, float_format="%.8f", lineterminator="\n").encode()
        actual[month] = [len(g), hashlib.sha256(buf).hexdigest()]
    if actual != MANIFEST["monthly"] or len(df) != sum(n for n, _ in actual.values()):
        raise ValueError("Legacy daily extract does not match the archived package")
    df["date"] = pd.to_datetime(df.date)
    return df


def load_seed():
    return verify(pd.read_csv(SEED, keep_default_na=False, dtype={"symbol": "string"}))


def rebuild(month, work):
    # Same regular session and last trade as the original US_DAILY exporter.
    import duckdb
    import subprocess

    raw = work / "bars.parquet"
    url = f"https://huggingface.co/datasets/mito0o852/OHLCV-1m/resolve/main/data/ohlcv_{month}.parquet"
    subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                    "--max-time", "240", "--retry", "3", "--retry-all-errors",
                    "-o", str(raw), url], check=True)
    with duckdb.connect(config={"threads": 3, "memory_limit": "4GB"}) as db:
        db.execute("SET TimeZone='UTC'")
        df = db.execute("""
            WITH src AS (
                SELECT CAST(ticker AS VARCHAR) AS symbol, "timestamp" AS ts,
                       timezone('America/New_York', "timestamp"::TIMESTAMPTZ) AS ny,
                       close::DOUBLE AS c
                FROM read_parquet(?) WHERE ticker IS NOT NULL
            )
            SELECT ny::DATE AS date, symbol, arg_max(c, ts) AS close
            FROM src WHERE ny::TIME >= TIME '09:30' AND ny::TIME < TIME '16:00'
            GROUP BY 1, 2 ORDER BY 1, 2
        """, [str(raw)]).df()
    raw.unlink()
    df = df.loc[df.close.gt(0) & df.symbol.ne("")].copy()
    buf = df.to_csv(index=False, float_format="%.8f", lineterminator="\n").encode()
    digest = hashlib.sha256(buf).hexdigest()
    print(month, len(df), digest, flush=True)
    if [len(df), digest] != MANIFEST["monthly"][month]:
        raise ValueError(f"Refusing unverified daily bars for {month}")
    return df


if __name__ == "__main__":
    if not SEED.exists():
        SEED.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            frames = [rebuild(m, Path(td)) for m in MANIFEST["monthly"]]
            verify(pd.concat(frames, ignore_index=True)).to_csv(SEED, index=False)
    df = load_seed()
    print("Verified frozen legacy extract", len(df), df.date.nunique(), "sessions")
