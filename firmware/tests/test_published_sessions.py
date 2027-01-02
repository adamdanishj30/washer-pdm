"""Rebuilding the dashboard must never drop a wash that is already on the site."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from build_clean_dashboard import load_published_sessions, merge_published, session_options  # noqa: E402


def wash(name, columns=12, rows=200, category="real"):
    return {"name": name, "displayName": name, "data": [[0] * columns] * rows, "category": category}


def test_wash_missing_on_disk_is_kept():
    out = merge_published({"new": wash("wash_cycle_2027-01-01_0818")}, {"old": wash("wash_cycle_2026-11-09_0658")})
    assert list(out) == ["new", "old"]


def test_fuller_copy_of_the_same_wash_wins_in_both_directions():
    full, short = wash("wash_cycle_2026-12-23_0651"), wash("wash_cycle_2026-12-23_065105", columns=6)
    assert list(merge_published({"short": short}, {"full": full})) == ["full"]
    assert list(merge_published({"full": full}, {"short": short})) == ["full"]


def test_two_washes_in_the_same_minute_are_not_merged():
    a, b = wash("wash_cycle_2026-12-23_065105"), wash("wash_cycle_2026-12-23_065140")
    assert len(merge_published({"a": a}, {"b": b})) == 2


def test_real_wash_is_not_demoted_to_a_test():
    real = wash("wash_cycle_2026-10-19_0022", columns=6)
    test = wash("wash_cycle_2026-10-19_0022", columns=6, category="test")
    assert list(merge_published({"t": test}, {"r": real})) == ["r"]


def test_real_washes_come_first_and_every_session_is_in_the_picker():
    out = merge_published({"t": wash("z", category="test"), "r": wash("a")}, {})
    assert list(out) == ["r", "t"]
    assert session_options(out).count("<option ") == 2


def test_published_file_round_trip():
    sessions = load_published_sessions()
    assert len([s for s in sessions.values() if s["category"] == "real"]) >= 52
    assert merge_published({}, sessions) == sessions
