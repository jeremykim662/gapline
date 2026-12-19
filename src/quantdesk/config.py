"""Settings every part of the project shares: where files live, the data split, contract sizes."""

from pathlib import Path

# The project folder (two levels above src/quantdesk/).
ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"
LOG_PATH = ROOT / "RESEARCH_LOG.md"

# Development data is everything up to and including DEV_END.
# Holdout data starts at HOLDOUT_START and stays locked until Jeremy approves a run.
DEV_END = "2023-12-31"
HOLDOUT_START = "2024-01-01"

# The words that unlock holdout data. See quantdesk/data/split.py.
UNLOCK_VARIABLE = "QUANTDESK_UNLOCK_HOLDOUT"
UNLOCK_VALUE = "yes-jeremy-approved"

# multiplier = dollars per one index point; tick_value = dollars per smallest price step.
CONTRACTS = {
    "MNQ": {"multiplier": 2.0, "tick_value": 0.50},
    "MES": {"multiplier": 5.0, "tick_value": 1.25},
    "M2K": {"multiplier": 5.0, "tick_value": 0.50},
    "NQ": {"multiplier": 20.0, "tick_value": 5.00},
    "ES": {"multiplier": 50.0, "tick_value": 12.50},
}

# Which Yahoo tickers stand in for each role in Track A.
ETF_TICKERS = {"nq": "QQQ", "es": "SPY", "zn": "IEF"}
FUT_TICKERS = {"nq": "NQ=F", "es": "ES=F", "zn": "ZN=F"}
