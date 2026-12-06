import hashlib
import json
import struct
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from leo.acquisition import adaptive_id
from leo.acquisition.adaptive_id import BLOCK_SAMPLES, Dwell
from tools.analyze_adaptive_id import replay
from tools.record_adaptive_id import capture_pairs, main, plan


class TwoReceivers:
    def __init__(self, clipped):
        self.stream = 0
        self.clipped = clipped
        self.restoration = None

    @contextmanager
    def open(self):
        try:
            yield self
        finally:
            self.restoration = {"verified": True}

    def capture(self, hz, ms):
        assert ms == 20
        self.stream += 1
        n = BLOCK_SAMPLES
        guard = 3 * n * self.stream
        samples = np.zeros((n, 2, 2), "<i2")
        samples[:, 0, :] = [7, 8]
        samples[:, 1, :] = [17, 18]
        if self.clipped:
            samples[-1, 0, 0] = 2047
        tags = b"".join(struct.pack("<IIQ", self.stream, k, guard + k * n) for k in range(3))
        receipt = dict(
            actual_if_hz=hz,
            attestation=dict(
                rfic_rate_hz=10_000_000,
                fpga_rate_hz=10_000_000,
                sample_size=8,
                actual_if_hz=hz,
                receiver_gains_db=[32, 32],
            ),
            receiver_ids=[0, 1],
            rx_mask=3,
            enabled_scan_mask=15,
            bytes_per_time_sample=8,
            metadata_record_bytes=16,
            metadata_format="SGM1-v6",
            stream_id=self.stream,
            guard_first_sample_counter=guard,
            guard_samples=n,
            first_sample_counter=guard + n,
            end_sample_counter=guard + 2 * n,
            witness_first_sample_counter=guard + 2 * n,
            sample_count=n,
        )
        return Dwell(bytearray(samples.tobytes()), tags, receipt, bytearray(n * 8))


def unpack_fake(wire, gain_db=None):
    assert gain_db == 32
    stream, index, counter = struct.unpack("<IIQ", wire)
    return SimpleNamespace(
        stream_id=stream,
        buffer_sequence=index,
        first_sample_sequence=counter,
        samples_per_channel=BLOCK_SAMPLES,
        iq_payload_bytes=BLOCK_SAMPLES * 8,
        ownership_epoch=12,
        missing_samples_before=0,
    )


def edge_reader(iq, **settings):
    assert settings["edge"] == "lower"
    assert iq.flags.c_contiguous
    i, q = iq[0].tolist()
    assert (i, q) in [(7, 8), (17, 18)]
    hit = i == 17
    return dict(status="detected" if hit else "no_detection", detected=hit)


def id_reader(conflicting=False):
    def read(iq, *, quality_flags, **settings):
        assert iq.flags.c_contiguous
        if quality_flags:
            return dict(status="invalid", activity_state="invalid", training_label=None)
        i, q = iq[0].tolist()
        assert q == i + 1
        word = i if conflicting else 7
        return dict(
            status="conditional_low15",
            activity_state="id_confirmed_active",
            number_low15=word,
            id_mask=0x7FFF,
            training_label=1,
            measured_epochs=i,
        )

    return read


def record(tmp_path, *, clipped=False, conflicting=False):
    cfg = plan(
        bank="1-4",
        edge="lower",
        pairs=1,
        seconds=30,
        edge_ms=20,
        id_ms=20,
        gain_db=32,
        seed=9,
        receiver_ids=(0, 1),
    )
    run = capture_pairs(
        tmp_path, cfg, TwoReceivers(clipped).open, edge_reader, id_reader(conflicting), stop=Event()
    )
    return run


def test_dual_explicit_plan(capsys):
    main(["plan", "--receivers", "both"])
    run = json.loads(capsys.readouterr().out)
    assert run["schema"] == "leo.adaptive-id-scan/v2" and run["receiver_ids"] == [0, 1]
    assert run["iq_layout"] == "time-major-I0-Q0-I1-Q1-le-ci16"


@pytest.mark.parametrize("gain", ["32.5", "63"])
def test_dual_plan_refuses_unsupported_paired_hold_gain(gain):
    with pytest.raises(SystemExit):
        main(["plan", "--receivers", "both", "--gain-db", gain])


@pytest.mark.parametrize("clipped,conflicting", [(False, False), (True, False), (False, True)])
def test_two_lanes_preserved_and_scored_once_capture_and_replay(
    tmp_path, monkeypatch, clipped, conflicting
):
    monkeypatch.setattr(adaptive_id, "unpack_dual_metadata", unpack_fake, raising=False)
    d = tmp_path / "dual"
    run = record(d, clipped=clipped, conflicting=conflicting)
    (raw,) = run["pairs"]
    analysis = replay(d, pilot_reader=edge_reader, id_reader=id_reader(conflicting))
    (pair,) = analysis["pairs"]
    assert analysis["receiver_ids"] == [0, 1]
    assert analysis["matched_edge_visits"] == 1
    assert analysis["conditional_id_visits"] == (0 if conflicting else 1)
    for role, live in [("id", raw["id_evidence"]), ("edge", raw["pilot"])]:
        assert live["selected_receiver"] == pair[role]["selected_receiver"] == 1
        assert live["receivers"] == pair[role]["receivers"]
        assert pair[role]["quality_flags"] == []
        assert len((d / raw[role]["file"]).read_bytes()) == raw[role]["sample_count"] * 8
        assert (d / raw[role]["metadata_file"]).suffix == ".sgm1"
    assert pair["id"]["confirmed_ids_low15"] == ([7, 17] if conflicting else [7])
    if clipped:
        assert pair["id"]["receivers"]["0"]["quality_flags"] == ["adc12_clipping"]
    if conflicting:
        assert pair["id"]["status"] == "receiver_conflict" and pair["id"]["number_low15"] is None
        assert pair["id"]["receivers"]["1"]["number_low15"] == 17
        assert pair["training_label"] is None


@pytest.mark.parametrize(
    "tamper", ["sample_count", "metadata", "witness", "counters", "lane_flags"]
)
def test_dual_replay_rejects_mislabeled_or_corrupted_capture(tmp_path, monkeypatch, tamper):
    monkeypatch.setattr(adaptive_id, "unpack_dual_metadata", unpack_fake, raising=False)
    d = tmp_path / "bad"
    run = record(d)
    leg = run["pairs"][0]["edge"]
    if tamper == "sample_count":
        leg["sample_count"] *= 2
    elif tamper == "lane_flags":
        leg["receiver_quality_flags"]["1"] = ["adc12_clipping"]
    else:
        key = "witness" if tamper == "witness" else "metadata"
        path = d / leg[key + "_file"]
        data = bytearray(path.read_bytes())
        data[16] ^= 1
        path.write_bytes(data)
        if tamper == "counters":
            leg["metadata_sha256"] = hashlib.sha256(data).hexdigest()
    (d / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError):
        replay(d, pilot_reader=edge_reader, id_reader=id_reader())
