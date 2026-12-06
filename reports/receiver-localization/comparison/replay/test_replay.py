"""Check the published pairs and the scientific distinction between the two inputs."""
import json
from pathlib import Path

from summarize import BUILD, distance_km

HERE=Path(__file__).resolve().parent


def test_width_comparison_retains_controls():
    for filename,decision in (("replay.json","complete"),("withheld.json","withheld")):
        record=json.loads((HERE/filename).read_bytes())
        assert record["build"]==BUILD
        small,wide=record["runs"]
        assert (small["width_km"],wide["width_km"])==(25,50)
        assert small["decision"]==wide["decision"]==decision
        assert small["half_width_km"]*2==small["width_km"]
        assert wide["half_width_km"]*2==wide["width_km"]
        assert small["arms"]==wide["arms"]
        assert small["glrt_points"]==wide["glrt_points"]
        assert (record["identical_positions"] is True)==(decision=="complete")
        assert bool(wide["arms"])==(decision=="complete")


def test_counterfactual_uses_same_epoch_and_only_causal_elements():
    experiment=json.loads((HERE/"same-sky.json").read_bytes())
    positive=json.loads((HERE/"replay.json").read_bytes())
    assert experiment["simulated"] is True
    assert experiment["first_midpoint_utc_ns"]==positive["runs"][0]["first_delivery_utc_ns"]
    assert experiment["first_midpoint_utc_ns"]-500_000_000>experiment["catalog_received_utc_ns"]
    assert list(experiment["counts"])==["1","2","4","8","16"]
    for result in experiment["counts"].values():
        assert 0<=result["within_10_km"]<=experiment["draws"]
        assert 0<=result["median_km"]<=result["p90_km"]


def test_distance_uses_kilometres():
    assert abs(distance_km((0,0),(0,1))-111.19508)<1e-5
