from datetime import date

from quantdesk.research_log import append_entry


def test_two_entries_are_both_kept_and_the_first_is_unchanged(tmp_path):
    log = tmp_path / "LOG.md"
    log.write_text("# Research log\n", encoding="utf-8")

    append_entry("first idea", "h1", "r1", "d1", "res1", log_path=log, today=date(2026, 12, 17))
    after_first = log.read_text(encoding="utf-8")
    append_entry("second idea", "h2", "r2", "d2", "res2", skeptic="veto", log_path=log, today=date(2026, 12, 18))
    after_second = log.read_text(encoding="utf-8")

    assert after_second.startswith(after_first)
    assert "## 2026-12-17: first idea" in after_second
    assert "## 2026-12-18: second idea" in after_second
    assert "- **Skeptic's verdict:** pending" in after_first
    assert "- **Skeptic's verdict:** veto" in after_second
