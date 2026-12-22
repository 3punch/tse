import polars as pl
import pathlib

for f in [
    "data/raw/iran_market_daily.parquet",
    "data/raw/gold_dollar_5m.parquet",
    "data/raw/gold_usd_5m.parquet",
    ".cache/phase12/Ayar_etf.csv",
    ".cache/phase12/gold_real.csv",
    ".cache/phase12/usd_real.csv",
]:
    p = pathlib.Path(f)
    print("=" * 70)
    print(f, "exists:", p.exists())
    if not p.exists():
        continue
    try:
        if p.suffix == ".csv":
            df = pl.read_csv(p, infer_schema_length=2000)
        else:
            df = pl.read_parquet(p)
        print("shape:", df.shape)
        print("cols:", df.columns)
        print("dtypes:", [str(t) for t in df.dtypes])
        with pl.Config(tbl_cols=-1, tbl_width_chars=240):
            print(df.head(3))
            print(df.tail(2))
    except Exception as e:
        print("ERR", repr(e))
