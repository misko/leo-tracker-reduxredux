import hashlib
import json

import pytest

from tools import replay_rooftop_burst as replay


def write_products(_, staging, family_size, *, chronological=False):
    for name in replay.PRODUCTS:
        if chronological and name == "random-linear-fits.png":
            continue
        (staging / name).write_text(f"{name}-{family_size}")


def test_publication_is_complete_repeatable_and_preserves_existing_results(tmp_path, monkeypatch):
    output = tmp_path / "report"
    monkeypatch.setattr(replay, "analyze", write_products)
    assert replay.run(tmp_path / "burst", output) == "wrote report"
    sums = json.loads((output / "sha256.json").read_text())
    assert sums == {
        name: hashlib.sha256((output / name).read_bytes()).hexdigest() for name in replay.PRODUCTS
    }
    assert replay.run(tmp_path / "burst", output) == "verified existing report"
    with pytest.raises(ValueError, match="different or incomplete"):
        replay.run(tmp_path / "burst", output, 25)
    assert (output / replay.PRODUCTS[0]).read_text().endswith("-24")


def test_partial_analysis_leaves_no_report(tmp_path, monkeypatch):
    def fail(_, staging, __, *, chronological=False):
        (staging / "partial").touch()
        raise ValueError("invalid evidence")

    monkeypatch.setattr(replay, "analyze", fail)
    with pytest.raises(ValueError, match="invalid evidence"):
        replay.run(tmp_path / "burst", tmp_path / "report")
    assert list(tmp_path.iterdir()) == []


def test_archived_mode_seals_only_historical_products(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "analyze", write_products)
    dest = tmp_path / "report"
    replay.run(tmp_path / "burst", dest, chronological=True)
    assert set(json.loads((dest / "sha256.json").read_text())) == (
        set(replay.PRODUCTS) - {"random-linear-fits.png"}
    )


def test_output_cannot_overwrite_recording_or_qnap(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        replay.run(tmp_path, tmp_path / "report")
    with pytest.raises(ValueError, match="outside"):
        replay.run(tmp_path, "/mnt/qnap01/analysis")
