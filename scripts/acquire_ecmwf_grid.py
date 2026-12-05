"""Run the isolated CAIST V3 ECMWF grid acquisition from the checkout."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.ecmwf_grid_acquisition import main


if __name__ == "__main__":
    raise SystemExit(main(ROOT))
