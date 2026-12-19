"""Adds entries to RESEARCH_LOG.md. Every backtest calls this before anyone reads its numbers."""

from datetime import date
from pathlib import Path

from quantdesk.config import LOG_PATH


def append_entry(
    title: str,
    hypothesis: str,
    rule: str,
    data: str,
    result: str,
    skeptic: str = "pending",
    log_path: Path = LOG_PATH,
    today: date | None = None,
) -> None:
    """Write one dated entry at the end of the research log. Earlier entries are never changed."""
    today = today or date.today()
    entry = (
        f"\n## {today.isoformat()}: {title}\n\n"
        f"- **Hypothesis:** {hypothesis}\n"
        f"- **Exact rule:** {rule}\n"
        f"- **Data used:** {data}\n"
        f"- **Result:** {result}\n"
        f"- **Skeptic's verdict:** {skeptic}\n"
    )
    with open(log_path, "a", encoding="utf-8") as log_file:
        log_file.write(entry)
