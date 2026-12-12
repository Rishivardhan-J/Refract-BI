"""Write a deterministic 1M-row sales CSV (~40 MB) for the load test: `python make_big.py [out.csv] [rows]`."""
import sys
from pathlib import Path

import duckdb

out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "big_sales.csv")
n = int(sys.argv[2]) if len(sys.argv) > 2 else 1_000_000
con = duckdb.connect(":memory:")
con.execute("SELECT setseed(0.7)")
con.execute(f"""
COPY (
  SELECT i AS order_id,
         DATE '2023-01-01' + CAST(floor(random() * 1095) AS INTEGER) AS order_date,
         ['North','South','East','West','Central'][1 + CAST(floor(random() * 5) AS INTEGER)] AS region,
         'Product ' || chr(65 + CAST(floor(random() * 8) AS INTEGER)) AS product,
         CASE WHEN random() < 0.5 THEN 'Online' WHEN random() < 0.6 THEN 'Retail' ELSE 'Partner' END AS channel,
         1 + CAST(floor(random() * 19) AS INTEGER) AS quantity,
         round(30 + random() * 220, 2) AS amount
  FROM range(1, {n} + 1) t(i)
) TO '{out}' (HEADER, DELIMITER ',')
""")
print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {n:,} rows)")
