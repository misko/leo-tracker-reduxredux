import hashlib
import json

import pytest

from leo.contracts import rooftop_ground_tracks as contract
from leo.storage import minute_ground_tracks as maps
from leo.storage.minute_profiles import SECOND_FS05_SCHEMA, artifacts


def test_checked_clock_source_and_maps_are_bound_to_original_summary():
    filenames = contract.filenames(1)
    clock = dict(clock=1, status="position_candidate", **filenames)
    source = dict(
        schema="leo.rooftop-ground-track-clock/v1",
        recording="burst",
        clock=1,
        status="position_candidate",
        name="STARLINK-A",
        norad=12345,
        tle=dict(
            provider="station",
            line1="1 ...",
            line2="2 ...",
            element_epoch_utc_ns=1,
            collected_utc_ns=2,
            catalog_sha256="f" * 64,
        ),
        midpoint_bounds_utc_ns=[10, 30],
        midpoint_utc_ns=20,
        science=dict(
            utc_ns=[10, 15, 20, 25, 30],
            latitude_deg=[1, 2, 3, 4, 5],
            longitude_deg=[-20, -19, -18, -17, -16],
            altitude_m=[500000] * 5,
        ),
        rf=dict(status="conditional_xy", observed_span_s=[0.075, 0.6]),
        elevation=dict(
            status="unavailable",
            reference_surface=dict(
                status="available",
                height_m=0,
                station_revision="roof",
                tle_deg=[11, 12, 13, 14, 15],
                rf_conditional_deg=[21, 22, 23, 24, 25],
            ),
        ),
        rf_axes=dict(
            status="available",
            axes={"X": dict(values_m=[0, 1, 2])},
            elapsed_s=[0, 0.5, 1],
            frame="rotating ECEF",
            source="held RF",
        ),
        tle_agreement=dict(status="available", radius_m=317.0, peer_n=211, p50_m=135.0),
    )
    manifest = dict(
        schema="leo.rooftop-ground-tracks/v1",
        recording="burst",
        algorithm_name="FULLSAMP05",
        status="analyzed",
        clocks=[clock],
    )
    files = {
        maps.MANIFEST: json.dumps(manifest).encode(),
        "full/" + filenames["json"]: json.dumps(source).encode(),
        "full/" + filenames["global_png"]: b"global",
        "full/" + filenames["local_png"]: b"local",
    }
    seal = {p: hashlib.sha256(raw).hexdigest() for p, raw in files.items()}
    parent = {"summary.json": "1" * 64}
    bundle = dict(
        schema=contract.SUPPLEMENT_SCHEMA,
        recording="burst",
        summary_sha256="1" * 64,
        parent_seal_sha256=contract.parent_seal_hash(parent),
        artifacts=seal,
    )
    clocks = [{"clock": 1}]
    extra = maps.supplemental_assets("burst", clocks, parent, bundle)
    for assets in (extra, artifacts(seal, SECOND_FS05_SCHEMA)):
        result = maps.projection("burst", clocks, assets, lambda a: files[a["path"]])
        (c,) = result["clocks"]
        assert c["status"] == "position_candidate" and c["rf_status"] == "conditional_xy"
        assert (
            c["tle"]["line1"] == "1 ..." and c["global_png"] == "full--" + filenames["global_png"]
        )
        assert c["midpoint_bounds_ms"] == 0.00002
        assert c["tle_agreement"]["radius_m"] == 317.0
        assert c["elevation"] == dict(
            verified_height=False,
            height_m=0,
            station_revision="roof",
            tle_deg=[11, 13, 15],
            rf_conditional_deg=[21, 23, 25],
        )
        assert c["rf_axes"]["axes"]["X"]["values_m"] == [0, 1, 2]
        assert c["rf_observed_span_s"] == [0.075, 0.6]
        assert [p["utc_ns"] for p in c["positions"]] == [10, 20, 30]
        with pytest.raises(ValueError):
            maps.projection("other", clocks, assets, lambda a: files[a["path"]])
    with pytest.raises(ValueError):
        maps.supplemental_assets("burst", clocks, {"summary.json": "2" * 64}, bundle)
    with pytest.raises(ValueError, match="parent report"):
        maps.supplemental_assets("burst", clocks, dict(parent, sidecar="2" * 64), bundle)
    with pytest.raises(ValueError):
        maps.supplemental_assets(
            "burst",
            clocks,
            parent,
            dict(bundle, artifacts={**seal, "full/../secret.json": "0" * 64}),
        )
    for name in filenames.values():
        incomplete = {k: v for k, v in extra.items() if k != "full--" + name}
        with pytest.raises(ValueError, match="file set"):
            maps.projection("burst", clocks, incomplete, lambda a: files[a["path"]])
    files["full/" + filenames["json"]] = b"{}"
    with pytest.raises(ValueError):
        maps.projection("burst", clocks, extra, lambda a: files[a["path"]])
