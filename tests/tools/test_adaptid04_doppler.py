import hashlib
import json

import pytest

from tools import adaptid04_doppler as d
from tools.adaptid04_edges import PILOT_ALIAS_HZ, SAMPLES


def fixture(folder):
    def write(name, heading, lines):
        (folder / name).write_text("\n".join([heading, *lines]) + "\n")

    start = 2**48
    write(
        "native-visits.csv",
        "visit,channel,role,start,end",
        [
            f"0,1,edge,{start},{start + SAMPLES}",
            f"1,1,id,{start + 440000},{start + 440000 + SAMPLES}",
        ],
    )
    write(
        "edge-lanes.csv",
        "visit,channel,rx,first_counter,valid,admissible_peaks,cfo_hz",
        [
            f"0,1,0,{start},True,1,-118000",
            f"0,1,1,{start},True,0,",
        ],
    )
    write(
        "per-receiver-words.csv",
        "visit,ch,rx,counter,word,measured,excluded_quality,measured_cfo_hz",
        [
            f"1,1,0,{start + 440000},4716,5,False,-50000",
            f"1,1,1,{start + 440000},4716,4,False,-12500",
        ],
    )
    write("candidate-witnesses.csv", "ch,word,first_visit,first_rx,second_visit,second_rx", [])
    return [
        dict(
            ch=1,
            word=4716,
            visits=3,
            peak_measured=8,
            heldout_visits=1,
            heldout_receiver_witnesses=[dict(visit=1, rx=0)],
        )
    ]


def test_observed_sign_physical_midpoints_and_exact_receiver(tmp_path):
    candidates = fixture(tmp_path)
    edge, reads, duration = d.observations(tmp_path, candidates)
    assert edge[0, 0]["khz"] == pytest.approx((-118_000 + PILOT_ALIAS_HZ) / 1000)
    assert reads[0]["khz"] == pytest.approx(-50)
    assert reads[0]["t"] - edge[0, 0]["t"] == pytest.approx(0.044)
    assert reads[0]["held"] and not reads[1]["repeat"]
    assert duration == pytest.approx(0.064)
    candidates[0]["heldout_receiver_witnesses"] = [dict(visit=9, rx=0)]
    with pytest.raises(ValueError, match="witness"):
        d.observations(tmp_path, candidates)


def test_periodic_alias_does_not_change_frequency():
    for frequency in (-250_000, -30_000, 0, 140_000):
        assert d.wrapped_khz(frequency) == pytest.approx(d.wrapped_khz(frequency + PILOT_ALIAS_HZ))


def test_backfill_seals_inputs_and_handles_no_repeated_word(tmp_path):
    fixture(tmp_path)
    run = tmp_path / "run.json"
    run.write_text("{}")
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    report = dict(
        run_id=tmp_path.name,
        status="complete",
        algorithm="ADAPTID04",
        source_manifest_sha256=sha(run),
        native={"id": {"candidates": []}},
        artifacts=[],
        artifact_sha256={name: sha(tmp_path / name) for name in d.SOURCES},
    )
    raw = json.dumps(report).encode()
    (tmp_path / "report.json").write_bytes(raw)
    d.backfill(tmp_path)
    d.backfill(tmp_path)
    receipt = json.loads((tmp_path / "edge-id-doppler.json").read_bytes())
    assert (tmp_path / "report.json").read_bytes() == raw
    assert (tmp_path / d.PNG).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert receipt["png_sha256"] == sha(tmp_path / d.PNG)
    assert receipt["report_sha256"] == hashlib.sha256(raw).hexdigest()
    (tmp_path / "per-receiver-words.csv").write_text("corrupt")
    with pytest.raises(ValueError, match="evidence changed"):
        d.backfill(tmp_path)
