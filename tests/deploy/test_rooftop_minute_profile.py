from configparser import ConfigParser
from pathlib import Path
from shlex import split


def test_installed_minute_service_selects_the_one_second_profile_and_finish_based_timer():
    units = Path(__file__).resolve().parents[2] / "deploy/systemd"
    service = ConfigParser(strict=False)
    timer = ConfigParser()
    service.read(units / "leo-rooftop-minute-capture.service")
    timer.read(units / "leo-rooftop-minute-capture.timer")
    args = split(service["Service"]["ExecStart"])
    assert args[1:] == [
        "tools/record_rooftop_minute.py", "capture", "--window-ms", "1000",
        "--second-tunings", "balanced-three",
        "--max-unpublished", "6", "--max-analysis-age-s", "300",
    ]
    assert timer["Timer"]["OnUnitInactiveSec"] == "60s"
