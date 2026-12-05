"""Capture a scheduled triplet of independent 60 MS/s rooftop windows."""

import argparse
import hashlib
import json
import math
import os
import secrets
import shutil
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO), str(REPO / "reports/2026_11_29_rooftop_manual_id")]
import manual_trial as trial  # noqa: E402

from leo.contracts.starlink_frequency import (  # noqa: E402
    DIRECT_XYZ_IF_HZ,
    SECOND_XYZ_RF_BANDWIDTH_HZ,
    TIGHT_XYZ_RF_BANDWIDTH_HZ,
    channel_from_id_if,
    id_if_hz,
    second_xyz_tuning,
)
from tools import publish_rooftop_minutes as publication  # noqa: E402
from tools import verify_rooftop_second as direct_proof  # noqa: E402
from tools.rooftop_direct1000 import CAPTURE_SCHEMA as DIRECT_CAPTURE_SCHEMA  # noqa: E402
from tools.rooftop_direct1000 import GUARD_SECONDS, XYZ_IF_HZ  # noqa: E402
from tools.run_satellite_id_scan import RADIO_LOCK, RESERVE, lock, write_json  # noqa: E402

ROOT = Path("/srv/bulk/leo/rooftop-minute")
SECOND = 1_000_000_000
MINUTE = 60 * SECOND
MAX_ATTEMPTS = 5
SAMPLES_PER_REFILL = 1_500_000
REFILL_NS = 25_000_000
LEGACY_RECEIPT = "spf.rooftop-continuous-id-verification/v1"
NEXT_GAIN_MODE = {"manual": "slow_attack", "slow_attack": "manual"}
PLAN_PAIRS = tuple((ch, mode) for ch in range(1, 5) for mode in NEXT_GAIN_MODE)
UNIFORM_CHANNEL = "independent-channel-v1"
BALANCED_PAIRS = "balanced-pairs-v1"
FIXED_XYZ = "fixed-channel-2-xyz-v1"
PAIRED_XYZ = "paired-channel-2-xyz-v1"
TRIPLET_XYZ = "triplet-channel-2-xyz-v1"
XYZ_PROFILES = (
    (XYZ_IF_HZ, SECOND_XYZ_RF_BANDWIDTH_HZ),
    (DIRECT_XYZ_IF_HZ, SECOND_XYZ_RF_BANDWIDTH_HZ),
    (DIRECT_XYZ_IF_HZ, TIGHT_XYZ_RF_BANDWIDTH_HZ),
)
WINDOWS_MS = (200, 400, 1000)
WINDOWS_PER_TRIPLET = 3


def assignment(plan_id, ordinal, selection=BALANCED_PAIRS):
    """Reproduce a scheduled slot, including in-flight plans from earlier releases."""
    if selection in (FIXED_XYZ, PAIRED_XYZ, TRIPLET_XYZ):
        return 2, "manual"
    if selection == UNIFORM_CHANNEL:
        # Four channels divide the hash range exactly. A fresh draw for each
        # observation permits consecutive repeats, including within the same triplet.
        draw = hashlib.sha256(f"channel-v1/{plan_id}/{ordinal}".encode()).digest()[0]
        flip = hashlib.sha256(f"gain-v1/{plan_id}/{ordinal // 2}".encode()).digest()[0]
        return 1 + (draw & 3), ("manual", "slow_attack")[(flip ^ ordinal) & 1]
    if selection != BALANCED_PAIRS:
        raise ValueError("unknown rooftop channel selection method")
    block, offset = divmod(ordinal, len(PLAN_PAIRS))

    def key(pair):
        ch, mode = pair
        return hashlib.sha256(f"rooftop-v1/{plan_id}/{block}/{ch}/{mode}".encode()).digest()

    return sorted(PLAN_PAIRS, key=key)[offset]


def read_control(root):
    try:
        doc = json.loads((root / "control.json").read_bytes())
    except FileNotFoundError:
        return dict(schema_version=1, enabled=False, updated_utc_ns=0, expires_utc_ns=0)
    if (
        doc.get("schema_version") != 1
        or type(doc.get("enabled")) is not bool
        or type(doc.get("updated_utc_ns")) is not int
        or "expires_utc_ns" not in doc
        or (doc["expires_utc_ns"] is not None and type(doc["expires_utc_ns"]) is not int)
    ):
        raise ValueError("invalid rooftop minute schedule control")
    return doc


def set_control(root, enabled, minutes=None):
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 30):
        raise ValueError("a bounded schedule must last between one and 30 minutes")
    root.mkdir(parents=True, exist_ok=True)
    now = time.time_ns()
    expires = (now + minutes * MINUTE if minutes is not None else None) if enabled else now
    doc = dict(schema_version=1, enabled=enabled, updated_utc_ns=now, expires_utc_ns=expires)
    write_json(root / "control.json", doc)
    return doc


def enabled(root, now, *, headroom_ns=0):
    control = read_control(root)
    end = control["expires_utc_ns"]
    return control["enabled"] and (end is None or now + headroom_ns < end)


def slot_id(utc_ns):
    return datetime.fromtimestamp(utc_ns // SECOND, UTC).strftime("%Y%m%dT%H%M%SZ")


def sync_directory(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_directory(stage, target):
    # The native verifier just hashed the science and witness files from disk.
    # Flush every file before exposing the completed recording to an offline worker.
    for file in stage.iterdir():
        with file.open("rb") as stream:
            os.fsync(stream.fileno())
    sync_directory(stage)
    stage.rename(target)
    sync_directory(target.parent)
    sync_directory(stage.parent)


def read_verified(
    stage,
    planned_mode,
    planned_channel=None,
    planned_window_ms=None,
    *,
    planned_if_hz=None,
    planned_rf_bandwidth_hz=None,
):
    from tools import rooftop_profile400 as profile

    receipt = json.loads((stage / "verified.json").read_bytes())
    bracket = json.loads((stage / "host-utc-bracket.json").read_bytes())
    raw_manifest = (stage / "capture.json").read_bytes()
    digest = hashlib.sha256(raw_manifest).hexdigest()
    manifest = json.loads(raw_manifest)
    mode = receipt.get("gain_mode")
    if mode not in NEXT_GAIN_MODE or (planned_mode is not None and mode != planned_mode):
        raise ValueError("verified gain mode disagrees with scheduled window")
    actual_if = receipt["actual_if_hz"]
    windows = {LEGACY_RECEIPT: 200, profile.RECEIPT_SCHEMA: 400, direct_proof.SCHEMA: 1000}
    window_ms = windows.get(receipt.get("schema"))
    if window_ms is None or (planned_window_ms is not None and window_ms != planned_window_ms):
        raise ValueError("verified receipt schema disagrees with scheduled window length")
    channel = 2 if window_ms == 1000 else channel_from_id_if(actual_if)
    bandwidth = receipt["rf_bandwidth_hz"]
    if planned_rf_bandwidth_hz is not None and planned_rf_bandwidth_hz != bandwidth:
        raise ValueError("verified RF bandwidth disagrees with the scheduled window")
    if window_ms == 1000:
        requested_if = receipt["requested_if_hz"]
        second_xyz_tuning(requested_if, bandwidth)
    else:
        requested_if = id_if_hz(channel)
    if (
        (planned_channel is not None and channel != planned_channel)
        or (planned_if_hz is not None and planned_if_hz != requested_if)
        or type(actual_if) is not int
        or receipt.get("requested_if_hz") != requested_if
        or manifest["configuration"]["requested_if_hz"] != requested_if
        or abs(actual_if - requested_if) > 4  # same RFIC tolerance as the native verifier
    ):
        raise ValueError("verified IF disagrees with the scheduled rooftop channel")
    gains = []
    for key in ("attestation", "post_capture_attestation"):
        attested = manifest[key]
        if attested["actual_if_hz"] != actual_if:
            raise ValueError("pre/post RFIC IF readback disagrees with the capture receipt")
        if window_ms == 1000 and attested.get("rf_bandwidth_hz") != bandwidth:
            raise ValueError("pre/post RFIC bandwidth disagrees with the capture receipt")
        gain = attested["hardware_gain_db"]
        if (
            attested["gain_mode"] != mode
            or type(gain) not in (int, float)
            or not math.isfinite(gain)
            or (mode == "manual" and gain != 30)
        ):
            raise ValueError("pre/post RFIC gain readback disagrees with the capture receipt")
        gains.append(gain)
    science_frames = window_ms // 25
    count = science_frames * SAMPLES_PER_REFILL
    cfg = manifest["configuration"]
    if window_ms == 400 and (
        manifest.get("schema") != profile.CAPTURE_SCHEMA
        or cfg != receipt.get("configuration")
        or cfg.get("window_ms") != window_ms
        or cfg.get("refill_us") != 25_000
        or cfg.get("samples_per_frame") != SAMPLES_PER_REFILL
        or cfg.get("requested_dma_buffers") != 8
        or receipt.get("requested_dma_buffers") != 8
        or receipt["witness"]["first_sample_sequence"] != receipt["end_sample_sequence"]
    ):
        raise ValueError("unexpected 400 ms profile geometry or exclusive-end witness")
    required = dict(
        verified=True,
        serial=trial.roof.SERIAL,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=bandwidth if window_ms == 1000 else SECOND_XYZ_RF_BANDWIDTH_HZ,
        frames=science_frames,
        acquired_frames=science_frames + 1,
        samples_per_rx=count,
        iq_bytes=count * 4,
        source_capture_sha256=digest,
    )
    if window_ms == 1000:
        witness = receipt["witness"]
        if (
            manifest.get("schema") != DIRECT_CAPTURE_SCHEMA
            or cfg != receipt.get("configuration")
            or cfg.get("serial") != trial.roof.SERIAL
            or cfg.get("uri") != f"ip:{trial.roof.HOST}"
            or any(
                cfg.get(k) != v
                for k, v in direct_proof.expected_profile(requested_if, bandwidth).items()
            )
            or witness["first_sample_sequence"] != receipt["end_sample_sequence"]
            or witness["iq_bytes"] != SAMPLES_PER_REFILL * 4
            or manifest["restoration"]["verified"] is not True
        ):
            raise ValueError("unexpected one-second direct profile or exclusive-end witness")
        required.update(
            uri=cfg["uri"],
            gain_mode="manual",
            hardware_gain_db=30,
            missing_samples=0,
            gap_boundaries=0,
        )
    else:
        required.update(
            whole_capture_iq_bytes=(count + SAMPLES_PER_REFILL) * 4,
            payload_counter_interval_bracketed=True,
            sealed_before_download=True,
            consecutive_hardware_counters=True,
            no_observed_overrun=True,
            rx_restored=True,
        )
        if window_ms == 400 and cfg.get("manual_gain_db") != 30:
            raise ValueError("unexpected 400 ms profile manual setpoint")
        if window_ms == 200:
            required.update(manual_gain_db=30 if mode == "manual" else None)
    if any(receipt.get(k) != v for k, v in required.items()):
        raise ValueError("verified receipt disagrees with scheduled radio, gain, timing or size")
    if (
        bracket["source_capture_sha256"] != digest
        or bracket["after_acquisition_close_utc_ns"] <= bracket["before_arm_utc_ns"]
        or receipt["end_sample_sequence"] - receipt["first_sample_sequence"] != count
    ):
        raise ValueError("host bracket or sample interval disagrees with the verified capture")
    return digest, receipt, bracket, gains


def receipt_digest(stage, planned_mode=None, planned_channel=None):
    return read_verified(stage, planned_mode, planned_channel)[0]


class SchedulePaused(RuntimeError):
    pass


@contextmanager
def open_backend(work, prepare, *, window_ms=400):
    from tools import rooftop_profile400 as profile

    if window_ms == 1000:
        from tools import fixed_xyz_second as second

        bench, _, radio, _ = second.load_station(second.DIRECT_TOOLS, "rooftop")
    elif window_ms == 400:
        from pluto_plus.hardware.preflight import verify_metadata_runtime

        verify_metadata_runtime(3)
        scripts = Path(os.environ.get("PLUTO_V065_PROFILE_SCRIPTS", profile.HOST_TOOLS))
        bench, verify, _, api, _ = profile.load_tools(scripts)
    elif window_ms == 200:
        bench, verify, radio = trial.roof.rooftop_release()
        if (
            hashlib.sha256(Path(verify.__file__).read_bytes()).hexdigest()
            != trial.roof.CHANNEL_EXTENDED_SHA256["verify"]
        ):
            raise ValueError(
                "expected the channel 1–4 v0.65 continuous-burst recorder and verifier"
            )
    else:
        raise ValueError(f"unsupported rooftop window: {window_ms} ms")
    ledger = work / "budget.json"
    bench.initialize(ledger, check_automation=False)
    if window_ms != 1000:
        prior = profile.prior_path(ledger) if window_ms == 400 else work / "prior-50-verified.json"
        write_json(prior, verify.verify_capture(trial.BASELINE))

    @contextmanager
    def guard(path, *, seconds):
        # The scheduler holds the station lock. The lower recorder also takes PPU's serial lock.
        # Reserve each finite RF attempt in the existing v0.65 ledger before IIO opens the device.
        prepare()
        with bench.ledger_lock(path):
            doc = json.loads(path.read_bytes())
            attempt = bench.reserve(
                doc,
                seconds,
                time.monotonic_ns(),
                Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            )
            bench.save(path, doc)
            try:
                yield
            except BaseException as exc:
                attempt.update(outcome="failed", error=repr(exc))
                raise
            else:
                attempt["outcome"] = "complete"
            finally:
                attempt.update(ended_utc=bench.utc(), ended_monotonic_ns=time.monotonic_ns())
                bench.save(path, doc)

    def single(
        stage,
        mode,
        channel,
        *,
        requested_if_hz=XYZ_IF_HZ,
        rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ,
    ):
        if window_ms == 1000:
            return second.record_scheduled(
                stage,
                ledger,
                bench,
                radio,
                guard,
                mode=mode,
                channel=channel,
                requested_if_hz=requested_if_hz,
                rf_bandwidth_hz=rf_bandwidth_hz,
            )
        if window_ms == 400:
            config = profile.qualified_profile(api, id_if_hz(channel), mode)
            return profile.record_profile(stage, ledger, config, bench, api, guard)
        capture = partial(
            radio._capture_reference,
            reference_lo_hz=id_if_hz(channel),
            dwell_ms=200,
            guard_factory=guard,
        )
        trial.roof.record_science_burst(
            capture, stage, ledger, prior, manual_gain_db=30 if mode == "manual" else None
        )

    try:
        yield single
    finally:
        with bench.ledger_lock(ledger):
            doc = json.loads(ledger.read_bytes())
            doc["closed_utc"] = bench.utc()
            bench.save(ledger, doc)


def _update(statefile, row, status, detail, **fields):
    row.update(status=status, detail=detail, updated_utc_ns=time.time_ns(), **fields)
    write_json(statefile, row)
    return row


def state_path(root, row):
    return root / "states" / (row["id"] + ".json")


def window_rows(at_ns, first_gain_mode=None, *, plan=None):
    cycle = slot_id(at_ns)
    # An in-flight record written by a pre-AGC worker describes three manual captures.
    modes = (
        (first_gain_mode, NEXT_GAIN_MODE[first_gain_mode], first_gain_mode)
        if first_gain_mode is not None
        else ("manual", "manual", "manual")
    )
    rows = []
    window_ms = plan.get("window_ms", 200) if plan else 200
    for index, mode in enumerate(modes, 1):
        channel = 2  # all workers predating the randomized plan used the channel 2 marker IF.
        provenance = {}
        xyz_if = XYZ_IF_HZ
        bandwidth = SECOND_XYZ_RF_BANDWIDTH_HZ
        if plan and "plan_id" in plan:
            ordinal = plan["first_ordinal"] + index - 1
            selection = plan.get("channel_selection", BALANCED_PAIRS)
            channel, mode = assignment(plan["plan_id"], ordinal, selection)
            if selection == PAIRED_XYZ:
                # Alternation survives triplet, restart and retry boundaries using the persisted
                # ordinal. Randomize which arm starts each independent station plan.
                first = hashlib.sha256(f"xyz-v1/{plan['plan_id']}".encode()).digest()[0]
                xyz_if = DIRECT_XYZ_IF_HZ if (first ^ ordinal) & 1 else XYZ_IF_HZ
            elif selection == TRIPLET_XYZ:
                # One of each per triplet. Rotate the first arm between triplets so that
                # every tuning occupies each capture position once over three triplets.
                first = hashlib.sha256(f"xyz-triplet-v1/{plan['plan_id']}".encode()).digest()[0]
                triplet = plan["first_ordinal"] // WINDOWS_PER_TRIPLET
                xyz_if, bandwidth = XYZ_PROFILES[(first + triplet + ordinal) % len(XYZ_PROFILES)]
            provenance = dict(
                plan_id=plan["plan_id"],
                plan_ordinal=ordinal,
                plan_start_utc_ns=plan["plan_start_utc_ns"],
                channel_selection=selection,
            )
        rows.append(
            dict(
                schema_version=1,
                id=f"{cycle}-{index:02d}",
                cycle_id=cycle,
                window_index=index,
                scheduled_utc_ns=at_ns,
                attempts=0,
                rejected_overflows=0,
                planned_channel=channel,
                planned_if_hz=xyz_if if window_ms == 1000 else id_if_hz(channel),
                planned_gain_mode=mode,
                planned_manual_gain_db=30 if mode == "manual" else None,
                planned_window_ms=window_ms,
                **(
                    dict(
                        planned_tuning=second_xyz_tuning(xyz_if, bandwidth),
                        planned_rf_bandwidth_hz=bandwidth,
                    )
                    if window_ms == 1000
                    else {}
                ),
                **provenance,
            )
        )
    return rows


def summarize(rows):
    statuses = {row["status"] for row in rows}
    status = next(iter(statuses)) if len(statuses) == 1 else "partial"
    return dict(status=status, cycle_id=rows[0]["cycle_id"], windows=rows)


def read_cadence(root):
    path = root / "cadence.json"
    if path.exists():
        return json.loads(path.read_bytes())
    # Migration from existing triplets. Their last terminal state was written at service finish.
    last = max((root / "states").glob("????????T??????Z-??.json"), default=None)
    if last is None:
        return None
    rows = [json.loads(p.read_bytes()) for p in last.parent.glob(last.name[:-7] + "??.json")]
    if len(rows) != 3 or any(r["status"] == "capturing" for r in rows):
        raise ValueError("previous triplet has no complete finish time")
    finished = max(r["updated_utc_ns"] for r in rows)
    doc = dict(
        schema_version=1,
        cycle_id=rows[0]["cycle_id"],
        clock_source="prior_window_states",
        finished_utc_ns=finished,
        next_eligible_utc_ns=finished + MINUTE,
        host_boot_id=None,
        next_eligible_monotonic_ns=None,
    )
    modes = [r.get("planned_gain_mode") for r in sorted(rows, key=lambda r: r["window_index"])]
    if modes[0] in NEXT_GAIN_MODE and modes[1] == NEXT_GAIN_MODE[modes[0]]:
        doc["next_first_gain_mode"] = modes[1]
    ordered = sorted(rows, key=lambda row: row["window_index"])
    if "plan_id" in ordered[0]:
        seed = ordered[0]["plan_id"]
        first = ordered[0]["plan_ordinal"]
        if any(
            row["plan_id"] != seed or row["plan_ordinal"] != first + i
            for i, row in enumerate(ordered)
        ):
            raise ValueError("inconsistent rooftop plan in previous triplet")
        doc.update(
            plan_id=seed, plan_start_utc_ns=ordered[0]["plan_start_utc_ns"], next_ordinal=first + 3
        )
    write_json(path, doc)
    return doc


def wait_for_cadence(root, clock, monotonic, boot, sleep):
    cadence = read_cadence(root)
    while cadence is not None:
        if not enabled(root, clock()):
            return False
        if cadence["host_boot_id"] == boot:
            remaining = cadence["next_eligible_monotonic_ns"] - monotonic()
        else:
            remaining = cadence["next_eligible_utc_ns"] - clock()
        if remaining <= 0:
            break
        # A reload can fire OnActiveSec early. Sleep under the capture lock, outside the RF lock.
        sleep(min(1, remaining / SECOND))
    return enabled(root, clock())


def analysis_pacing(
    root,
    now_ns,
    max_unpublished,
    max_analysis_age_s,
    max_running_age_s=None,
    *,
    start_period_s=None,
):
    names = publication.unpublished_names(root)
    oldest = names[0] if names else None

    def scheduled_age(name):
        if name is None:
            return None
        scheduled = datetime.strptime(name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        return max(0, now_ns // SECOND - int(scheduled.timestamp()))

    age = scheduled_age(oldest)
    counts = dict(pending=0, analyzing=0, retry_delayed=0, retry_ready=0)
    claimed = []
    next_retry = None
    for name in names:
        job = publication.job_state(root / "work" / f"{name}.json")
        if job.get("status") == "analyzing":
            counts["analyzing"] += 1
            claimed.append(name)
        elif job.get("status") == "analysis_failed":
            retry = job.get("retry_after_s", 0)
            if retry > now_ns / SECOND:
                counts["retry_delayed"] += 1
                next_retry = retry if next_retry is None else min(retry, next_retry)
            else:
                counts["retry_ready"] += 1
        else:
            counts["pending"] += 1
    reasons = []
    if max_unpublished is not None and len(names) + WINDOWS_PER_TRIPLET > max_unpublished:
        reasons.append("insufficient_analysis_capacity")
    waiting_age = age
    running_overdue = False
    diagnostics = {}
    if max_running_age_s is not None:
        running = {
            name for name in claimed if publication.analysis_running(root / "recordings" / name)
        }
        oldest_waiting = next((name for name in names if name not in running), None)
        oldest_running = min(running, default=None)
        waiting_age = scheduled_age(oldest_waiting)
        running_age = scheduled_age(oldest_running)
        running_overdue = running_age is not None and running_age >= max_running_age_s
        diagnostics = dict(
            live_running=len(running),
            unconfirmed_analyzing=len(claimed) - len(running),
            oldest_waiting_recording=oldest_waiting,
            oldest_waiting_age_s=waiting_age,
            oldest_running_recording=oldest_running,
            oldest_running_age_s=running_age,
            max_running_age_s=max_running_age_s,
        )
    if (
        max_analysis_age_s is not None
        and waiting_age is not None
        and waiting_age >= max_analysis_age_s
    ):
        reasons.append("oldest_unpublished_overdue")
    if running_overdue:
        reasons.append("oldest_running_overdue")
    state = dict(
        schema="leo.rooftop-analysis-pacing/v1",
        checked_utc_ns=now_ns,
        status="deferred" if reasons else "admitted",
        reasons=reasons,
        unpublished=len(names),
        **counts,
        oldest_recording=oldest,
        oldest_scheduled_age_s=age,
        next_retry_utc_s=next_retry,
        reserved_windows=WINDOWS_PER_TRIPLET,
        max_unpublished=max_unpublished,
        max_analysis_age_s=max_analysis_age_s,
        **diagnostics,
    )
    if start_period_s is not None:
        state["start_period_s"] = start_period_s
    write_json(root / "pacing.json", state)
    return state


def evidence(
    stage,
    planned_mode,
    planned_channel,
    previous=None,
    *,
    planned_window_ms=None,
    planned_if_hz=None,
    planned_rf_bandwidth_hz=None,
):
    digest, receipt, bracket, gains = read_verified(
        stage,
        planned_mode,
        planned_channel,
        planned_window_ms,
        planned_if_hz=planned_if_hz,
        planned_rf_bandwidth_hz=planned_rf_bandwidth_hz,
    )
    before, after = bracket["before_arm_utc_ns"], bracket["after_acquisition_close_utc_ns"]
    window_ms = receipt["frames"] * 25
    gap_bracket = None
    if previous:
        # Bound current science start minus previous science end. Each capture has
        # one 25 ms witness following its own science interval.
        gap_bracket = [
            max(0, before - previous["after_acquisition_close_utc_ns"] + REFILL_NS),
            after
            - previous["before_arm_utc_ns"]
            - (window_ms + previous.get("window_ms", 200)) * 1_000_000
            - REFILL_NS,
        ]
        if gap_bracket[1] < gap_bracket[0]:
            gap_bracket = None  # host UTC bounds do not establish this separation
    return dict(
        capture_manifest_sha256=digest,
        capture_mode="independent",
        window_ms=window_ms,
        science_samples=receipt["samples_per_rx"],
        science_bytes=receipt["iq_bytes"],
        whole_capture_iq_bytes=(receipt["samples_per_rx"] + SAMPLES_PER_REFILL) * 4,
        channel=2 if window_ms == 1000 else channel_from_id_if(receipt["actual_if_hz"]),
        **(
            dict(
                tuning=second_xyz_tuning(receipt["requested_if_hz"], receipt["rf_bandwidth_hz"]),
                rf_bandwidth_hz=receipt["rf_bandwidth_hz"],
            )
            if window_ms == 1000
            else {}
        ),
        requested_if_hz=receipt["requested_if_hz"],
        actual_if_hz=receipt["actual_if_hz"],
        gain_mode=receipt["gain_mode"],
        manual_gain_db=gains[0] if receipt["gain_mode"] == "manual" else None,
        gain_before_db=gains[0],
        gain_after_db=gains[1],
        previous_gap_samples=None,
        previous_gap_host_bracket_ns=gap_bracket,
        before_arm_utc_ns=before,
        after_acquisition_close_utc_ns=after,
        first_sample_sequence=receipt["first_sample_sequence"],
        end_sample_sequence=receipt["end_sample_sequence"],
    )


def restoration_uncertain(stage):
    if not stage.is_dir():
        return False  # The pinned recorder creates its output before opening IIO.
    try:
        doc = json.loads((stage / "capture.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return True
    if doc.get("cleanup_errors"):
        return True
    restore = doc.get("restoration")
    if doc.get("schema") == DIRECT_CAPTURE_SCHEMA and "before" in doc:
        return (restore or {}).get("verified") is not True or not doc.get(
            "context_closed_monotonic_ns"
        )
    return restore is not None and restore.get("verified") is not True


def acquire(root, work, rows, backend, prepare, sleep):
    from tools import rooftop_profile400 as profile

    handoff = {}
    with backend(work, prepare) as single:
        for row in rows:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                prepare()
                stage = work / f"window-{row['window_index']:02d}-attempt-{attempt:02d}"
                _update(
                    state_path(root, row),
                    row,
                    "capturing",
                    f"Acquiring independent {row['planned_window_ms']} ms",
                    attempts=attempt,
                )
                try:
                    tuning = (
                        dict(
                            requested_if_hz=row["planned_if_hz"],
                            rf_bandwidth_hz=row["planned_rf_bandwidth_hz"],
                        )
                        if row["planned_window_ms"] == 1000
                        else {}
                    )
                    single(stage, row["planned_gain_mode"], row["planned_channel"], **tuning)
                except SchedulePaused as exc:
                    # The native ledger rechecks authorization before opening the radio.
                    _update(state_path(root, row), row, "skipped", str(exc), attempts=attempt - 1)
                    raise
                except OSError as exc:
                    if row["planned_window_ms"] in (400, 1000):
                        rejected = isinstance(exc, profile.RestoredOverflow)
                    else:
                        rejected = stage.is_dir() and trial.rejected_overflow(exc, stage)
                    if not rejected:
                        raise
                    _update(
                        state_path(root, row),
                        row,
                        "capturing",
                        "Dropped overflow with verified restoration",
                        rejected_overflows=row["rejected_overflows"] + 1,
                    )
                    if attempt == MAX_ATTEMPTS:
                        _update(
                            state_path(root, row), row, "failed", "Restored DMA overflows exhausted"
                        )
                    else:
                        sleep(1)
                else:
                    previous = handoff.get(str(row["window_index"] - 1))
                    fields = evidence(
                        stage,
                        row["planned_gain_mode"],
                        row["planned_channel"],
                        previous and previous["fields"],
                        planned_window_ms=row["planned_window_ms"],
                        planned_if_hz=row.get("planned_if_hz"),
                        planned_rf_bandwidth_hz=row.get("planned_rf_bandwidth_hz"),
                    )
                    handoff[str(row["window_index"])] = dict(stage=stage.name, fields=fields)
                    write_json(work / "handoff.json", handoff)
                    break


def finish(root, cursor, status, detail, clock, monotonic, boot):
    first_gain_mode = cursor.get("first_gain_mode")
    rows = window_rows(cursor["scheduled_utc_ns"], first_gain_mode, plan=cursor)
    work = root / "attempts" / rows[0]["cycle_id"]
    handoff_file = work / "handoff.json"
    handoff = json.loads(handoff_file.read_bytes()) if handoff_file.exists() else {}
    for row in rows:
        path = state_path(root, row)
        if path.exists():
            row.update(json.loads(path.read_bytes()))
        index = row["window_index"]
        entry = handoff.get(str(index))
        if not entry and row.get("status") == "capturing" and row["attempts"]:
            stage = work / f"window-{index:02d}-attempt-{row['attempts']:02d}"
            if restoration_uncertain(stage):
                set_control(root, False)
                detail = "Capture paused because receiver restoration could not be verified"
            elif (stage / "verified.json").exists() and (stage / "host-utc-bracket.json").exists():
                # Interruption after the native verifier returned but before the handoff commit.
                previous = handoff.get(str(index - 1))
                try:
                    fields = evidence(
                        stage,
                        row["planned_gain_mode"],
                        row["planned_channel"],
                        previous and previous["fields"],
                        planned_window_ms=row["planned_window_ms"],
                        planned_if_hz=row.get("planned_if_hz"),
                        planned_rf_bandwidth_hz=row.get("planned_rf_bandwidth_hz"),
                    )
                except (ValueError, KeyError, OSError):
                    pass
                else:
                    entry = handoff[str(index)] = dict(stage=stage.name, fields=fields)
                    write_json(handoff_file, handoff)
        if entry:
            target = root / "recordings" / row["id"]
            fields = entry["fields"]
            stage = target if target.exists() else work / entry["stage"]
            digest, receipt, _, _ = read_verified(
                stage,
                row["planned_gain_mode"],
                row["planned_channel"],
                row["planned_window_ms"],
                planned_if_hz=row.get("planned_if_hz"),
                planned_rf_bandwidth_hz=row.get("planned_rf_bandwidth_hz"),
            )
            if digest != fields["capture_manifest_sha256"]:
                raise ValueError("published capture disagrees with prepared handoff")
            fields.update(
                channel=row["planned_channel"],
                requested_if_hz=receipt["requested_if_hz"],
                actual_if_hz=receipt["actual_if_hz"],
            )
            if row["planned_window_ms"] == 1000:
                fields.update(
                    tuning=second_xyz_tuning(
                        receipt["requested_if_hz"], receipt["rf_bandwidth_hz"]
                    ),
                    rf_bandwidth_hz=receipt["rf_bandwidth_hz"],
                )
            if not target.exists():
                publish_directory(stage, target)
            _update(path, row, "verified", "Verified science and tail witness", **fields)
        elif row.get("status") in (None, "capturing"):
            _update(path, row, status, detail)
    # Persist the next eligibility deadline before dropping the durable handoff.
    path = root / "cadence.json"
    previous = json.loads(path.read_bytes()) if path.exists() else {}
    if previous.get("cycle_id") != rows[0]["cycle_id"]:
        finished = clock()
        finished_monotonic = monotonic()
        remaining = MINUTE
        cadence = dict(clock_source="capture_finish")
        if "start_period_s" in cursor:
            period = cursor["start_period_s"] * SECOND
            if cursor["start_boot_id"] == boot:
                elapsed = finished_monotonic - cursor["start_monotonic_ns"]
            else:
                # Completion after a reboot can only use the persisted UTC start.
                elapsed = finished - cursor["scheduled_utc_ns"]
            remaining = max(0, period - elapsed)
            cadence = dict(clock_source="capture_start", start_period_s=cursor["start_period_s"])
        next_plan = (
            dict(
                plan_id=cursor["plan_id"],
                plan_start_utc_ns=cursor["plan_start_utc_ns"],
                next_ordinal=cursor["first_ordinal"] + len(rows),
            )
            if "plan_id" in cursor
            else {}
        )
        write_json(
            path,
            dict(
                schema_version=1,
                cycle_id=rows[0]["cycle_id"],
                finished_utc_ns=finished,
                next_eligible_utc_ns=finished + remaining,
                host_boot_id=boot,
                next_eligible_monotonic_ns=finished_monotonic + remaining,
                **cadence,
                **next_plan,
            ),
        )
    (root / ".inflight.json").unlink()
    sync_directory(root)
    return summarize(rows)


def capture_slot(
    root,
    station_lock=RADIO_LOCK,
    *,
    backend=None,
    window_ms=400,
    second_tunings="current",
    start_period_s=None,
    max_unpublished=None,
    max_analysis_age_s=None,
    max_running_age_s=None,
    clock=time.time_ns,
    monotonic=time.monotonic_ns,
    sleep=time.sleep,
    disk_usage=shutil.disk_usage,
    boot_id=None,
):
    if window_ms not in WINDOWS_MS:
        raise ValueError(f"unsupported rooftop window: {window_ms} ms")
    if start_period_s is not None and (type(start_period_s) is not int or start_period_s < 1):
        raise ValueError("start-period-s must be a positive whole number of seconds")
    if second_tunings not in ("current", "balanced", "balanced-three") or (
        second_tunings != "current" and window_ms != 1000
    ):
        raise ValueError("balanced XYZ tuning is available only for one-second windows")
    if max_unpublished is not None and max_unpublished < WINDOWS_PER_TRIPLET:
        raise ValueError("max-unpublished must leave room for a complete triplet")
    if max_analysis_age_s is not None and max_analysis_age_s < 1:
        raise ValueError("max-analysis-age-s must be positive")
    if max_running_age_s is not None and (
        max_analysis_age_s is None or max_running_age_s < max_analysis_age_s
    ):
        raise ValueError("max-running-age-s requires a waiting age limit no greater than itself")
    if backend is None:
        backend = partial(open_backend, window_ms=window_ms)
    root.mkdir(parents=True, exist_ok=True)
    try:
        local_lock = lock(root / ".capture.lock", wait=False)
        local_lock.__enter__()
    except BlockingIOError:
        return {"status": "busy"}
    try:
        boot = boot_id or Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        cursor = root / ".inflight.json"
        if cursor.exists():
            return finish(
                root,
                json.loads(cursor.read_bytes()),
                "failed",
                "Capture process interrupted before verification",
                clock,
                monotonic,
                boot,
            )
        if not enabled(root, clock()) or not wait_for_cadence(root, clock, monotonic, boot, sleep):
            return {"status": "paused"}
        at_ns = clock()
        start_monotonic_ns = monotonic() if start_period_s is not None else None
        if max_unpublished is not None or max_analysis_age_s is not None:
            pacing = analysis_pacing(
                root, at_ns, max_unpublished, max_analysis_age_s, max_running_age_s,
                start_period_s=start_period_s,
            )
            if pacing["status"] == "deferred":
                return pacing
        for folder in ("states", "recordings", "attempts"):
            (root / folder).mkdir(exist_ok=True)
        previous = read_cadence(root) or {}
        selection = FIXED_XYZ if window_ms == 1000 else UNIFORM_CHANNEL
        if second_tunings == "balanced":
            selection = PAIRED_XYZ
        elif second_tunings == "balanced-three":
            selection = TRIPLET_XYZ
        plan = dict(scheduled_utc_ns=at_ns, channel_selection=selection, window_ms=window_ms)
        if start_period_s is not None:
            plan.update(
                start_period_s=start_period_s,
                start_monotonic_ns=start_monotonic_ns,
                start_boot_id=boot,
            )
        if "plan_id" in previous:
            plan.update(
                plan_id=previous["plan_id"],
                first_ordinal=previous["next_ordinal"],
                plan_start_utc_ns=previous["plan_start_utc_ns"],
            )
        else:
            plan.update(plan_id=secrets.token_hex(16), first_ordinal=0, plan_start_utc_ns=at_ns)
        rows = window_rows(at_ns, plan=plan)
        if state_path(root, rows[0]).exists():
            return summarize([json.loads(state_path(root, row).read_bytes()) for row in rows])
        work = root / "attempts" / rows[0]["cycle_id"]
        write_json(cursor, plan)
        if disk_usage(root).free < RESERVE + 6 * (window_ms // 25 + 1) * SAMPLES_PER_REFILL * 4:
            return finish(
                root, plan, "skipped", "Bulk storage reserve reached", clock, monotonic, boot
            )
        work.mkdir()
        for row in rows:
            _update(state_path(root, row), row, "capturing", "Waiting for station radio lock")

        def prepare():
            headroom = GUARD_SECONDS * SECOND if window_ms == 1000 else 0
            if not enabled(root, clock(), headroom_ns=headroom):
                raise SchedulePaused("Schedule paused or insufficient capture time before expiry")

        status, detail = "failed", "Capture ended before the window verified"
        try:
            with lock(station_lock, wait=False):
                prepare()
                acquire(root, work, rows, backend, prepare, sleep)
        except BlockingIOError as exc:
            if any(row["attempts"] for row in rows):
                detail = repr(exc)
            else:
                status, detail = "skipped", "Station radio lock is occupied"
        except SchedulePaused as exc:
            status, detail = "skipped", str(exc)
        except Exception as exc:
            detail = repr(exc)[:1200]
        return finish(root, plan, status, detail, clock, monotonic, boot)
    finally:
        local_lock.__exit__(None, None, None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    arm = commands.add_parser("arm")
    span = arm.add_mutually_exclusive_group(required=True)
    span.add_argument("--minutes", type=int, choices=range(1, 31), metavar="1..30")
    span.add_argument("--until-paused", action="store_true")
    commands.add_parser("pause")
    commands.add_parser("status")
    runner = commands.add_parser("capture")
    runner.add_argument("--window-ms", type=int, choices=WINDOWS_MS, default=400)
    runner.add_argument(
        "--second-tunings",
        choices=("current", "balanced", "balanced-three"),
        default="current",
        help="Use a fixed reference, alternate centers, or capture three profiles per triplet",
    )
    runner.add_argument("--station-lock", type=Path, default=RADIO_LOCK)
    runner.add_argument(
        "--start-period-s", type=int, help="Minimum seconds between admitted triplet starts"
    )
    runner.add_argument(
        "--max-unpublished", type=int, help="Maximum outstanding bursts including this triplet"
    )
    runner.add_argument(
        "--max-analysis-age-s",
        type=int,
        help="Defer at this unpublished age (waiting work when a running age limit is set)",
    )
    runner.add_argument(
        "--max-running-age-s",
        type=int,
        help="Allow active analysis this long from capture while keeping the waiting limit",
    )
    second = commands.add_parser(
        "fixed-xyz-1s", help="capture and decode a fixed channel 2 XYZ window"
    )
    second.add_argument("directory", type=Path, help="new run directory on writable storage")
    second.add_argument("--station", choices=("development", "rooftop"), default="development")
    second.add_argument("--windows", type=int, choices=range(1, 5), default=1)
    second.add_argument("--max-attempts", type=int, choices=range(1, 4), default=2)
    second.add_argument("--host-tools", type=Path, help="staged v065-direct directory")
    args = parser.parse_args()
    if args.root.resolve().is_relative_to("/mnt/qnap01"):
        parser.error("QNAP recordings are read-only")
    if args.root.resolve().is_relative_to("/srv/bulk") and not Path("/srv/bulk").is_mount():
        parser.error("bulk storage is not mounted")
    if args.command == "fixed-xyz-1s":
        from tools.fixed_xyz_second import DIRECT_TOOLS, collect

        result = collect(
            args.directory,
            station=args.station,
            windows=args.windows,
            max_attempts=args.max_attempts,
            host_tools=args.host_tools or DIRECT_TOOLS,
        )
    elif args.command == "capture":
        result = capture_slot(
            args.root,
            args.station_lock,
            window_ms=args.window_ms,
            second_tunings=args.second_tunings,
            start_period_s=args.start_period_s,
            max_unpublished=args.max_unpublished,
            max_analysis_age_s=args.max_analysis_age_s,
            max_running_age_s=args.max_running_age_s,
        )
    elif args.command == "status":
        result = {**read_control(args.root), "active": enabled(args.root, time.time_ns())}
        pacing = args.root / "pacing.json"
        if pacing.is_file():
            result["last_analysis_pacing_check"] = json.loads(pacing.read_bytes())
    else:
        result = set_control(args.root, args.command == "arm", getattr(args, "minutes", None))
    print(json.dumps(result), flush=True)
    return int(result.get("status") in ("failed", "partial"))


if __name__ == "__main__":
    sys.exit(main())
