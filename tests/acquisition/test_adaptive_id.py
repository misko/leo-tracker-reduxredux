import json
import struct
import zlib
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

import pytest

from leo.acquisition.adaptive_id import (
    BLOCK_BYTES,
    BLOCK_SAMPLES,
    Dwell,
    Receiver,
    frequencies,
    read_dwell,
)
from tools.record_adaptive_id import PairScheduler, capture_pairs, main, plan


@pytest.mark.parametrize(
    ("bank", "ch", "edge_lo", "id_lo"),
    [
        ("1-4", 1, 959687500, 1058476562),
        ("1-4", 2, 1209687500, 1308476562),
        ("5-8", 5, 1109687500, 1208476562),
        ("5-8", 8, 1859687500, 1958476562),
    ],
)
def test_frequency_plan(bank, ch, edge_lo, id_lo):
    assert frequencies(bank, "lower")[ch] == {"edge": edge_lo, "id": id_lo}
    assert frequencies(bank, "upper")[ch] == {"edge": edge_lo + 230625000, "id": id_lo}


def test_dry_run(capsys):
    main(["plan", "--seed", "24", "--host", "192.168.1.15"])
    doc = json.loads(capsys.readouterr().out)
    assert doc["seed"] == 24 and doc["targets"]["2"]["id"] == 1308476562
    assert doc["edge_ms"] == 120 and doc["id_ms"] == 240
    assert doc["policy"] == "id-confirmed-weighted-pairs-v1" and doc["pilot_role"] == "shadow_only"


def evidence(state):
    return {
        "activity_state": state,
        "training_label": 1 if state == "id_confirmed_active" else None,
    }


def test_feedback_uses_recent_evidence_and_keeps_other_channels_in_rotation():
    s = PairScheduler(range(1, 5), seed=17)
    visits = []
    for i in range(60):
        ch, selection = s.select(i, i)
        visits.append(ch)
        s.feedback(
            ch, evidence("id_confirmed_active" if ch == 1 else "unknown"), observed_s=i + 0.9
        )
        if i == 1:
            assert 1 < selection["weights"][1] <= 3
        if i == 0:
            assert ch == 1
    assert set(visits[:4]) == set(range(1, 5))
    assert set(visits[-8:]) == set(range(1, 5))
    assert s.select(60, 1000)[1]["weights"] == dict.fromkeys(range(1, 5), 1.0)
    s.feedback(3, evidence("id_confirmed_active"), observed_s=1001)
    s.feedback(3, evidence("invalid"), observed_s=1001)
    assert s.select(61, 1001)[1]["weights"][3] == 3
    s.feedback(3, evidence("sync_only"), observed_s=1002)
    assert s.select(62, 1002)[1]["weights"][3] == pytest.approx(2.6)
    assert s.select(63, 1006)[1]["weights"][3] == 1.0


def test_balanced_blocks_are_seeded_and_independent_of_feedback():
    def collect(active):
        scheduler = PairScheduler(range(1, 5), 17, "balanced")
        visits = []
        for i in range(24):
            ch, selection = scheduler.select(i, i)
            visits.append(ch)
            assert selection["selection_probability"] == 1 / (4 - i % 4)
            assert selection["block"] == i // 4
            scheduler.feedback(
                ch, evidence("id_confirmed_active" if ch == active else "unknown"), i
            )
        return visits

    visits = collect(1)
    assert visits == collect(4)
    for i in range(0, len(visits), 4):
        assert sorted(visits[i : i + 4]) == [1, 2, 3, 4]


class NativeBuffer:
    index = -1

    def refill(self):
        self.index += 1
        return struct.pack("<I", self.index)

    def read(self):
        return bytearray([self.index]) * BLOCK_BYTES


def header(packed):
    (i,) = struct.unpack("<I", packed)
    return SimpleNamespace(
        sample_rate_hz=10_000_000,
        samples_per_channel=BLOCK_SAMPLES,
        iq_payload_bytes=BLOCK_BYTES,
        buffer_sequence=i,
        stream_id=9,
        missing_samples_before=0,
        first_sample_sequence=42 + i * BLOCK_SAMPLES,
    )


def test_source_guard_and_endpoint_saved_separately():
    data = read_dwell(NativeBuffer(), 2, header)
    assert len(data.iq) == 2 * BLOCK_BYTES
    assert data.iq[:BLOCK_BYTES] == b"\x01" * BLOCK_BYTES
    assert data.iq[BLOCK_BYTES:] == b"\x02" * BLOCK_BYTES
    assert data.witness == b"\x03" * BLOCK_BYTES
    assert data.receipt["first_sample_counter"] == 42 + BLOCK_SAMPLES
    assert data.receipt["end_sample_counter"] == 42 + 3 * BLOCK_SAMPLES


def test_hardware_adapter_consumes_native_crc_and_closes_before_next_tune():
    from pluto_plus.counter_metadata import FRAME, FRAME_MAGIC, VALID_FLAGS

    lo = SimpleNamespace(attrs={"frequency": SimpleNamespace(value="0")})
    opened = []
    closed = []

    class PhysicalBuffer(NativeBuffer):
        def __init__(self, adc, samples, request, **opts):
            opened.append((samples, request, opts))

        def refill(self):
            (index,) = struct.unpack("<I", super().refill())
            raw = FRAME.pack(
                FRAME_MAGIC,
                1,
                80,
                7,
                VALID_FLAGS,
                3,
                index,
                1234 + index * BLOCK_SAMPLES,
                0,
                BLOCK_SAMPLES,
                BLOCK_BYTES,
                3,
                10_000_000,
                2,
                0,
                0,
                0,
            )
            return raw[:-4] + struct.pack("<I", zlib.crc32(raw[:-4]))

        def close(self):
            closed.append(True)

    baseline = SimpleNamespace(
        attr=lambda chan, attr: chan.attrs[attr].value,
        attest=lambda cfg, *_: {"actual_if_hz": cfg["requested_if_hz"]},
    )
    radio = Receiver(
        SimpleNamespace(MetadataBuffer=PhysicalBuffer), baseline, (None, None, None, lo, []), 40
    )
    d = radio.capture(1_058_476_562, 40)
    assert d.receipt["actual_if_hz"] == 1_058_476_562
    assert len(d.iq) == 2 * BLOCK_BYTES and len(d.metadata) == 4 * 80
    assert opened[0][0] == BLOCK_SAMPLES and opened[0][2] == {
        "metadata_capacity": 80,
        "direct_async_frames": 4,
        "drop_backlog_on_overrun": False,
    }
    assert closed == [True]


@pytest.mark.parametrize(
    "field",
    [
        "buffer_sequence",
        "first_sample_sequence",
        "stream_id",
        "missing_samples_before",
        "iq_payload_bytes",
    ],
)
def test_reject_changed_endpoint(field):
    def corrupt(raw):
        tag = header(raw)
        if tag.buffer_sequence == 2:
            setattr(tag, field, getattr(tag, field) + 1)
        return tag

    with pytest.raises(ValueError):
        read_dwell(NativeBuffer(), 1, corrupt)


def config(pairs=3):
    return plan(
        bank="1-4", edge="lower", pairs=pairs, seconds=30, edge_ms=20, id_ms=20, gain_db=40, seed=7
    )


class Radio:
    def __init__(self, log, fail_tune=None):
        self.log = log
        self.fail_tune = fail_tune
        self.restoration = None

    def capture(self, frequency, ms):
        self.log.append(frequency)
        if frequency == self.fail_tune:
            raise RuntimeError("test failure on ID")
        idx = len(self.log)
        first = 100 * idx
        return Dwell(
            bytearray(b"\0" * 16),
            b"tag",
            dict(
                actual_if_hz=frequency,
                first_sample_counter=first,
                end_sample_counter=first + 4,
                stream_id=idx,
                sample_count=4,
                guard_samples=4,
                arm_monotonic_ns=idx,
                arm_utc_ns=idx,
            ),
            bytearray(16),
        )

    @contextmanager
    def opened(self):
        try:
            yield self
        finally:
            self.restoration = {"verified": True}


def test_pairs_persist_after_every_edge_even_when_classifier_abstains_or_raises(tmp_path):
    log = []
    rx = Radio(log)

    def detector(iq, *, channel, edge, actual_if_hz):
        assert iq.shape == (4, 2) and edge == "lower"
        log.append("detect")
        if channel == 2:
            raise ArithmeticError("test classifier error")
        return {"detected": channel == 1, "status": "detected" if channel == 1 else "no_detection"}

    def id_reader(iq, *, channel, actual_if_hz, quality_flags):
        assert iq.shape == (4, 2) and actual_if_hz == frequencies("1-4", "lower")[channel]["id"]
        log.append("id_read")
        if channel == 3:
            raise ValueError("test reader error")
        return evidence("sync_only" if channel == 1 else "id_confirmed_active")

    dest = tmp_path / "record"
    r = capture_pairs(dest, config(), rx.opened, detector, id_reader, stop=Event())
    for i, row in enumerate(r["pairs"]):
        target = frequencies("1-4", "lower")[i + 1]
        assert log[4 * i : 4 * i + 4] == [target["edge"], target["id"], "id_read", "detect"]
        assert (dest / row["id"]["file"]).stat().st_size == 16
        assert row["edge_end_to_id_start_samples"] > 0 and row["status"] == "complete"
    assert r["pairs"][1]["pilot"]["status"] == "detector_error"
    assert [p["activity_state"] for p in r["pairs"]] == [
        "sync_only",
        "id_confirmed_active",
        "error",
    ]
    assert [p["training_label"] for p in r["pairs"]] == [None, 1, None]
    assert r["pairs"][1]["selection"]["weights"][1] == 1
    assert r["pairs"][2]["selection"]["weights"][2] > 1
    assert (
        r["restoration"]["verified"]
        and json.loads((dest / "run.json").read_bytes())["status"] == "complete"
    )
    with pytest.raises(FileExistsError):
        capture_pairs(dest, config(), rx.opened, detector, id_reader, stop=Event())


def test_partial_pair_and_restoration_survive_id_failure(tmp_path):
    dest = tmp_path / "partial"
    rx = Radio([], frequencies("1-4", "lower")[1]["id"])
    with pytest.raises(RuntimeError, match="failure on ID"):
        capture_pairs(dest, config(), rx.opened, None, None, stop=Event())
    r = json.loads((dest / "run.json").read_bytes())
    assert r["status"] == "failed" and r["restoration"]["verified"]
    (edge,) = r["pairs"]
    assert (
        edge["id"] is None
        and edge["status"] == "incomplete"
        and (dest / edge["edge"]["file"]).is_file()
    )


def test_flagged_id_science_preserved_and_never_confirms_activity(tmp_path):
    from leo.scanner.adaptive_id_evidence import analyze_adaptid02_capture_leg

    class ClippedRadio(Radio):
        def capture(self, frequency, ms):
            dwell = super().capture(frequency, ms)
            dwell.iq[:2] = b"\xff\x7f"
            return dwell

    cfg = config(pairs=1)
    rx = ClippedRadio([])
    (pair,) = capture_pairs(
        tmp_path / "flagged",
        cfg,
        rx.opened,
        lambda *_args, **_kwargs: {"status": "detected", "detected": True},
        analyze_adaptid02_capture_leg,
        stop=Event(),
    )["pairs"]
    assert pair["status"] == "complete" and pair["pilot"]["detected"]
    assert "adc12_format_unqualified" in pair["pilot"]["quality_flags"]
    assert pair["activity_state"] == "invalid" and pair["training_label"] is None
    assert pair["id_evidence"]["algorithm"] == cfg["capture_id_algorithm"] == "ADAPTID02"
    assert (tmp_path / "flagged" / pair["id"]["file"]).is_file()


def test_unphysical_gap_keeps_raw_dwell_pair_incomplete(tmp_path):
    log = []

    class OverlappingRadio(Radio):
        def capture(self, frequency, ms):
            dwell = super().capture(frequency, ms)
            if len(log) == 2:
                dwell.receipt.update(first_sample_counter=104, end_sample_counter=108)
            return dwell

    dest = tmp_path / "overlap"
    with pytest.raises(ValueError, match="edge witness and ID guard"):
        capture_pairs(dest, config(pairs=1), OverlappingRadio(log).opened, None, None, stop=Event())
    doc = json.loads((dest / "run.json").read_bytes())
    (row,) = doc["pairs"]
    assert doc["status"] == "failed" and row["status"] == "incomplete"
    assert row["training_label"] is None and all(
        (dest / row[k]["file"]).is_file() for k in ("edge", "id")
    )
