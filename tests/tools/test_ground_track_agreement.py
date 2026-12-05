import numpy as np
import pytest

from tools.build_ground_track_agreement import geometry
from tools.rooftop_burst_replay import tle_agreement as agreement


def test_ground_separation_at_antimeridian():
    lat = np.radians(0.1)
    a = [[-6900 * np.cos(lat), 6900 * np.sin(lat), 0]]
    b = [[-6900 * np.cos(lat), -6900 * np.sin(lat), 0]]
    pos, sep = geometry(a, b)
    assert pos[0, 2] == pytest.approx(521863, abs=0.001)
    assert sep[0] == pytest.approx(2 * lat * 6371008.8)
    assert geometry(a, a)[1][0] == 0


@pytest.fixture
def cohort(monkeypatch):
    # 103 distinct craft. Target must be excluded, then closest matched record
    # per craft retained, independent of the observed distance.
    craft = np.repeat(np.arange(103), 2)
    n = len(craft)
    times = np.arange(n)
    rows = dict(
        norad=craft,
        time_s=times,
        lead_h=np.tile([10.0, 11.0], 103),
        inc_deg=np.full(n, 43.0),
        alt_m=np.full(n, 490_000.0),
        abs_lat_deg=np.full(n, 35.0),
        distance_m=np.tile([600.0, 90_000.0], 103),
    )
    cutoff = 200 * agreement.HOUR_NS
    midpoint = cutoff + 30 * agreement.HOUR_NS
    monkeypatch.setattr(
        agreement, "_load", lambda: (dict(cutoff_utc_ns=cutoff, data_sha256="a" * 64), rows)
    )
    return dict(
        norad=0,
        element_epoch_ns=midpoint - 10 * agreement.HOUR_NS,
        midpoint_ns=midpoint,
        before_arm_ns=midpoint - 5_000_000_000,
        inclination_deg=43.0,
        altitude_m=490000.0,
        latitude_deg=-35.0,
    ), rows


def test_peer_count_is_target_excluded_unique_and_keeps_best_age_match(cohort):
    kwargs, rows = cohort
    rows["distance_m"][rows["norad"] == 0] = 99_000.0
    result = agreement.assess(**kwargs)
    assert result["peer_n"] == 102
    assert result["radius_m"] == result["p50_m"] == 600
    assert result["comparison_start_utc_ns"] == 2 * 1_000_000_000


def test_refuse_sparse_unmatched_peers_and_future_table(cohort):
    kwargs, rows = cohort
    rows["inc_deg"][rows["norad"] <= 8] = 80.0
    result = agreement.assess(**kwargs)
    assert result["status"] == "unavailable" and result["peer_n"] == 94
    assert "radius_m" not in result
    kwargs["element_epoch_ns"] = 190 * agreement.HOUR_NS
    kwargs["before_arm_ns"] = 200 * agreement.HOUR_NS
    assert "before arming" in agreement.assess(**kwargs)["reason"]


def test_asset_read_failure_is_distinct_from_scientific_abstention(cohort, monkeypatch):
    kwargs, _ = cohort

    def temporarily_unavailable():
        raise OSError("volume offline")

    monkeypatch.setattr(agreement, "_load", temporarily_unavailable)
    result = agreement.assess(**kwargs)
    assert result["status"] == "unavailable" and result["reason_code"] == "table_unavailable"


def test_packaged_causal_asset_and_real_supported_shell():
    metadata, rows = agreement._load()
    assert len(np.unique(rows["norad"])) == metadata["unique_spacecraft"] > 100
    assert metadata["cutoff_utc_ns"] > max(x["collected_utc_ns"] for x in metadata["catalogs"])
    result = agreement.assess(
        norad=58238,
        element_epoch_ns=1796373155102976000,
        midpoint_ns=1796431450659453101,
        before_arm_ns=1796431449000000000,
        inclination_deg=43.0058,
        altitude_m=486203.13,
        latitude_deg=38.3728,
    )
    assert result["peer_n"] >= 100
    assert 0 < result["p50_m"] < result["radius_m"]
