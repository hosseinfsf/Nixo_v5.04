"""Phase 3: Extended classifier tests (reports, replies, forwards, reposts, stale, edits, Persian)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.classify import classify_message, RepostTracker  # noqa: E402
from engine.pipeline.base import Classification  # noqa: E402


# --- Reports / recaps ---

def test_report_tp_hit_en():
    r = classify_message("TP1 hit at 4060")
    assert r.classification == Classification.REPORT


def test_report_pips_en():
    r = classify_message("+80 pips running")
    assert r.classification == Classification.REPORT


def test_report_tp_persian():
    r = classify_message("هدف اول رسید")
    assert r.classification == Classification.REPORT


def test_report_be_persian():
    r = classify_message("سر به سر")
    assert r.classification == Classification.REPORT


# --- Replies ---

def test_reply_ignored():
    r = classify_message("SL TO BE", is_reply=True)
    assert r.classification == Classification.REPLY


def test_reply_restates_direction():
    r = classify_message("BUY again", is_reply=True, restates_direction=True)
    assert r.classification == Classification.REPLY
    assert r.references_prior is True


# --- Forwards ---

def test_forward_ignored():
    r = classify_message("BUY XAUUSD NOW SL 4040 TP1 4060", is_forward=True)
    assert r.classification == Classification.FORWARD


# --- Stale ---

def test_stale_by_age():
    r = classify_message("BUY XAUUSD NOW SL 4040 TP1 4060", message_age_seconds=300, signal_validity_seconds=180)
    assert r.classification == Classification.STALE


def test_fresh_not_stale():
    r = classify_message("BUY XAUUSD NOW SL 4040 TP1 4060", message_age_seconds=30, signal_validity_seconds=180)
    assert r.classification == Classification.SIGNAL


# --- Edits ---

def test_edit_unchanged_levels_ignored():
    r = classify_message("SL: 4040 TP1: 4060", is_edit=True, prior_levels_match=True)
    assert r.classification == Classification.EDIT


def test_edit_old_untraded_ignored():
    r = classify_message("SL: 4050", is_edit=True, is_untraded_old_edit=True)
    assert r.classification == Classification.EDIT


# --- Reposts ---

def test_repost_detected():
    tracker = RepostTracker(window_seconds=300)
    now = 1000000
    assert tracker.is_repost("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now) is False
    tracker.record("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now)
    assert tracker.is_repost("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now + 100) is True


def test_repost_different_source_not_duplicate():
    tracker = RepostTracker(window_seconds=300)
    now = 1000000
    tracker.record("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now)
    assert tracker.is_repost("src2", "XAUUSD", "BUY", 4040.0, 4060.0, now) is False


def test_repost_expires_after_window():
    tracker = RepostTracker(window_seconds=300)
    now = 1000000
    tracker.record("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now)
    assert tracker.is_repost("src1", "XAUUSD", "BUY", 4040.0, 4060.0, now + 400) is False
