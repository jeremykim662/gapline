"""The development/holdout lock.

Prices up to DEV_END are "development" data: free to study.
Prices after that are the "holdout": kept unseen until Jeremy approves one final run.
Every price loader passes its data through restrict() so nobody reads the holdout by accident.
"""

import os

import pandas as pd

from quantdesk.config import DEV_END, UNLOCK_VALUE, UNLOCK_VARIABLE


class HoldoutLocked(Exception):
    """Raised when something asks for holdout data before Jeremy has approved it."""


def holdout_is_unlocked() -> bool:
    """Say whether the unlock words have been set in the environment."""
    return os.environ.get(UNLOCK_VARIABLE) == UNLOCK_VALUE


def restrict(df: pd.DataFrame, period: str) -> pd.DataFrame:
    """Keep only the rows the caller is allowed to see.

    "dev" keeps rows dated on or before DEV_END.
    "all" returns every row, but only if the holdout has been unlocked.
    Any other word is a mistake and raises ValueError.
    The frame's index must hold dates.
    """
    if period == "dev":
        dates = pd.to_datetime(df.index)
        return df.loc[dates <= pd.Timestamp(DEV_END)]
    if period == "all":
        if not holdout_is_unlocked():
            raise HoldoutLocked(
                f"Data after {DEV_END} is locked. It opens only with Jeremy's go-ahead "
                f"(the {UNLOCK_VARIABLE} environment variable)."
            )
        return df
    raise ValueError(f'period must be "dev" or "all", not {period!r}')
