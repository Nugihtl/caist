"""Run isolated BMKG administration, weather and nowcast acquisition."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data.bmkg.cli import main


if __name__ == "__main__":
    raise SystemExit(main(ROOT))
