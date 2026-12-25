"""Prepare checksum-locked MaleCNS data, without importing any trading client."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ['STONKFLY_DATA'] = str(ROOT / 'data' / 'malecns')

if __name__ == '__main__':
    from vendor.stonkfly.data import prepare
    prepare()
