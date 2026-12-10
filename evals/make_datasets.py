"""Generate the sample datasets used by evals: uv run python evals/make_datasets.py"""
from pathlib import Path

from refract.samples import SAMPLES

OUT = Path(__file__).parent / "datasets"

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, fn in SAMPLES.items():
        fn().write_parquet(OUT / f"{name}.parquet")
        print(f"wrote {OUT / (name + '.parquet')}")
