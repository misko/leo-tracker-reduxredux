import pytest

from tools.review_rooftop_minute_campaign import CELLS, report, tally


def window(n):
    channel, gain = CELLS[n % 8]
    return dict(
        id=f"b{n}",
        plan_ordinal=n,
        plan_id="a",
        planned_channel=channel,
        channel=channel,
        planned_gain_mode=gain,
        gain_mode=gain,
        capture_status="verified",
        status="analyzed",
        clock_count=1,
        accepted_frames=42,
        confirmed_ids=[30000],
        stable_x_bits=2,
    )


def test_counts_all_cells_and_retains_unverified_and_unpublished_denominators():
    rows = [window(k) for k in range(8)]
    rows[3].update(capture_status="skipped", channel=None, gain_mode=None)
    rows[4].update(status="pending_analysis")
    rows[5].update(
        status="no_clock", clock_count=0, accepted_frames=0, confirmed_ids=[], stable_x_bits=0
    )
    rows += [dict(window(7), plan_id="other"), window(9)]
    cells, complete, missing = tally(rows[::-1], "a")
    assert complete == 1 and missing == 1
    assert sum(c["scheduled"] for c in cells.values()) == 9
    assert cells[CELLS[3]]["verified"] == 0
    assert cells[CELLS[4]]["verified"] == 1 and cells[CELLS[4]]["published"] == 0
    assert cells[CELLS[5]]["published"] == 1 and cells[CELLS[5]]["with_id"] == 0
    assert cells[CELLS[1]]["frames"] == 84 and cells[CELLS[1]]["x_calls"] == 4
    assert "30 dB manual" in report(rows, "a", 0)


def test_rejects_mismatched_readback_and_duplicate_assignments():
    with pytest.raises(ValueError, match="verified"):
        tally([dict(window(1), channel=4)], "a")
    with pytest.raises(ValueError, match="assignment"):
        tally([window(1), window(1)], "a")
    with pytest.raises(ValueError, match="repeated"):
        tally([window(1), dict(window(1), plan_ordinal=2)], "a")
