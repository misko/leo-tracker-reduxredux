import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "deploy/scripts/stage-adaptive-id-api"


def test_restaging_existing_station_adds_route_once_and_preserves_other_api_changes(tmp_path):
    previous = tmp_path / "previous"
    api = previous / "src/leo/api"
    api.mkdir(parents=True)
    (previous / "src/leo/storage").mkdir()
    for name in ("app.py", "production.py"):
        text = (ROOT / "src/leo/api" / name).read_text().splitlines(keepends=True)
        api_lines = [s for s in text if "adaptive_id_scan" not in s]
        (api / name).write_text("# Station overlay\n" + "".join(api_lines))

    first, second = tmp_path / "first", tmp_path / "second"
    subprocess.run([STAGE, previous, first], check=True)
    subprocess.run([STAGE, first, second], check=True)
    for name in ("app.py", "production.py"):
        staged = (first / "src/leo/api" / name).read_bytes()
        assert staged.startswith(b"# Station overlay")
        assert (second / "src/leo/api" / name).read_bytes() == staged
    for name in ("api", "storage"):
        path = Path("src/leo") / name / "adaptive_id_scans.py"
        assert (second / path).read_bytes() == (ROOT / path).read_bytes()

    app = second / "src/leo/api/app.py"
    with app.open("a") as handle:
        handle.write("from leo.api.adaptive_id_scans import unexpected_station_override\n")
    failed = subprocess.run([STAGE, second, tmp_path / "conflict"], capture_output=True)
    assert failed.returncode and b"conflicting adaptiveID integration" in failed.stderr
    assert not (tmp_path / "conflict").exists()
