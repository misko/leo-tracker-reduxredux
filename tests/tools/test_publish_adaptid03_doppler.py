import hashlib
import json

import pytest
from PIL import Image

from tools.publish_adaptid03_doppler import publish


def test_checks_capture_and_receipt_then_seals_plot_before_sidecar(tmp_path):
    folder = tmp_path / "adaptive-id-20261206T184848Z-644f5e7f"
    folder.mkdir()
    (folder / "run.json").write_bytes(b"capture")
    source = hashlib.sha256(b"capture").hexdigest()
    details = {"run_id": folder.name, "source_manifest_sha256": source}
    (folder / "report.json").write_text(json.dumps(details))
    plot, receipt = tmp_path / "original.png", tmp_path / "receipt.json"
    Image.new("RGB", (4, 4)).save(plot)
    expected = hashlib.sha256(plot.read_bytes()).hexdigest()
    wrong = details | {"png_sha256": "0" * 64}
    receipt.write_text(json.dumps(wrong))
    with pytest.raises(ValueError, match="receipt"):
        publish(folder, plot, receipt)
    assert not (folder / "adaptid03-doppler.png").exists()
    receipt.write_text(json.dumps(details | {"png_sha256": expected}))
    publish(folder, plot, receipt)
    publish(folder, plot, receipt)
    assert (folder / "adaptid03-doppler.png").read_bytes() == plot.read_bytes()
    assert json.loads((folder / "adaptid03-doppler.json").read_bytes())["png_sha256"] == expected
