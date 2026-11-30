"""Collect bounded counter-attested ID/X/Y/Z visits through firmware scan v3."""

import argparse
import fcntl
import hashlib
import json
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from leo.scanner.position_scan import position_targets

RATE = 10_000_000
OPERATOR_RATE = 15_000_000
LEGACY_SURVEY_RATE = 20_000_000
SURVEY_RATES = (OPERATOR_RATE, LEGACY_SURVEY_RATE)
TIGHT_SELECTION = "operator_fixed_ch2_tight_revisit"
TIGHT_SECONDS = 120
TIGHT_REVISIT_MS = 1120
PACED_DWELL_MS = 120
PACED_TRANSITION_MS = 100
PACED_REVISIT_MS = 960
URI = "ip:192.168.1.20"
SERIAL = "1040005e0b100007100010000bf33a5d4d"
STAGES = {
    "xyz": ("id", "X", "Y", "Z"),
    "id-x-prefix": ("id", "X"),
    "x-id": ("X", "id"),
    "xy-id": ("X", "Y", "id"),
    "zxy-id": ("Z", "X", "Y", "id"),
}


def plan(channel, tuning_offset_hz=0, profiles=STAGES["xyz"]):
    xyz = [t.if_center_hz for t in position_targets() if t.channel == channel]
    nominal = (round(xyz[0] - 97.5 * 234_375), *xyz)
    by_field = dict(zip(STAGES["xyz"], nominal, strict=True))
    return tuple(by_field[field] + tuning_offset_hz for field in profiles)


def fixed_raster(nominal):
    from pluto_plus.adaptive_scan_radio import _attest_identity, _default_factory

    radio = _default_factory(URI, SERIAL, rx_mask=3)
    radio.open()
    try:
        _attest_identity(radio, URI, SERIAL)
        snapshot = radio.read_receiver_settings_readback()
        try:
            actual = []
            for frequency in nominal:
                for nudge in (0, *(n for k in range(1, 13) for n in (-k, k))):
                    candidate = frequency + nudge
                    # A previous request can already have rounded to this
                    # value. Stage away to force a physical reprogramming.
                    radio.write_center_frequency_bufferless(frequency + 500_000)
                    radio.write_center_frequency_bufferless(candidate)
                    if round(radio.read_center_frequency()) == candidate:
                        actual.append(candidate)
                        break
                else:
                    raise RuntimeError(f"no exact getter on the local raster near {frequency}")
            return tuple(actual)
        finally:
            radio.restore_receiver_settings_readback(snapshot)
    finally:
        radio.close()


def target_offsets(profiles, tuning_offset_hz, x_prefix):
    # The midpoint of X bits 39..63 is 4.5 tone spacings above the old X tuning.
    return tuple(tuning_offset_hz + (1_054_687 if x_prefix and p == "X" else 0) for p in profiles)


def wide_offsets(profiles, rate, *, z_velocity=False):
    shifts = {
        15_000_000: {"id": 0, "X": -703_125, "Y": -703_125, "Z": -703_125},
        20_000_000: {"id": 0, "X": -3_984_375, "Y": -3_515_625, "Z": -3_515_625},
        # k=-12 admits the entire X word and the 12 late record markers.
        30_720_000: {"id": 0, "X": -9_023_438, "Y": -3_515_625, "Z": -3_515_625},
    }
    if z_velocity:
        if rate != 20_000_000 or "Z" not in profiles:
            raise ValueError("the Z and Vx tuning requires a Z visit at 20 MS/s")
        shifts[rate]["Z"] += round(28.5 * 234_375)
    return tuple(shifts[rate][name] for name in profiles)


@dataclass(frozen=True)
class CapturePlan:
    width: int
    dwell_ms: int
    rx_mask: int
    nominal_hz: tuple
    offsets_hz: tuple

    @property
    def requested_hz(self):
        return tuple(f + d for f, d in zip(self.nominal_hz, self.offsets_hz, strict=True))


def capture_plan(
    channel,
    rate,
    profiles=STAGES["xyz"],
    tuning_offset_hz=0,
    x_prefix=False,
    z_velocity=False,
    id_marker_shift=False,
    wide_marker_band=False,
    paired_axes=False,
    sustainable_revisit=False,
    high_xyz=False,
):
    if high_xyz:
        if (
            channel != 2
            or rate != RATE
            or profiles != STAGES["xyz"]
            or any(
                (
                    tuning_offset_hz,
                    x_prefix,
                    z_velocity,
                    id_marker_shift,
                    wide_marker_band,
                    paired_axes,
                    sustainable_revisit,
                )
            )
        ):
            raise ValueError("high XYZ requires a four-tuning 10 MS/s CH2 scan")
        # Bits 39..63 are contiguous on each axis. The native narrow ID decoder
        # uses its original center; the shifted wideband ID tuning loses markers at 8 MHz.
        return CapturePlan(8_000_000, 200, 1, plan(channel), (0, 1_054_687, 1_054_687, 1_054_687))
    if sustainable_revisit:
        if (
            channel != 2
            or rate not in (20_000_000, 25_000_000)
            or profiles != STAGES["xyz"]
            or any(
                (
                    tuning_offset_hz,
                    x_prefix,
                    z_velocity,
                    id_marker_shift,
                    wide_marker_band,
                    paired_axes,
                )
            )
        ):
            raise ValueError("paced 20/25 MS/s capture requires the conventional four CH2 fields")
        # Use the same shifted ID and whole-coordinate tunings at both rates.
        _, *axes = wide_offsets(profiles, 20_000_000)
        return CapturePlan(rate * 9 // 10, PACED_DWELL_MS, 1, plan(channel), (2_109_375, *axes))
    if paired_axes or rate == 25_000_000:
        if (
            not paired_axes
            or rate != 25_000_000
            or channel != 2
            or profiles != STAGES["xyz"]
            or any((tuning_offset_hz, x_prefix, z_velocity, id_marker_shift, wide_marker_band))
        ):
            raise ValueError("paired-axis capture requires the dedicated CH2 25 MS/s plan")
        return CapturePlan(
            22_500_000, 180, 1, plan(channel), (2_109_375, 8_554_687, -6_445_313, -6_445_313)
        )
    if id_marker_shift and (rate != OPERATOR_RATE or "id" not in profiles):
        raise ValueError("the shifted ID marker tuning requires an ID visit at 15 MS/s")
    if z_velocity and rate != 20_000_000:
        raise ValueError("the Z and Vx tuning requires 20 MS/s")
    width, dwell = {
        RATE: (8_000_000, 360),
        15_000_000: (12_000_000, 240),
        20_000_000: (18_000_000, 240),
        30_720_000: (28_000_000, 120),
    }[rate]
    if wide_marker_band:
        if not id_marker_shift:
            raise ValueError("the 13.5 MHz marker test requires the shifted ID tuning at 15 MS/s")
        width = 13_500_000
    offsets = (
        target_offsets(profiles, tuning_offset_hz, x_prefix)
        if rate == RATE
        else wide_offsets(profiles, rate, z_velocity=z_velocity)
    )
    if id_marker_shift:
        offsets = tuple(
            value + (2_109_375 if field == "id" else 0)
            for field, value in zip(profiles, offsets, strict=True)
        )
    return CapturePlan(
        width, dwell, 3 if rate == RATE else 1, plan(channel, profiles=profiles), offsets
    )


def capture(
    directory,
    channel,
    duration,
    gain,
    tuning_offset_hz=0,
    profiles=STAGES["xyz"],
    x_prefix=False,
    rate=RATE,
    gain_mode="manual",
    survey_selection=None,
    dispatch_guard=None,
    z_velocity=False,
    id_marker_shift=False,
    wide_marker_band=False,
    paired_axes=False,
    tight_revisit=False,
    sustainable_revisit=False,
    high_xyz=False,
):
    from pluto_plus.adaptive_scan import ScanOutcome, VisitResult
    from pluto_plus.adaptive_scan_campaign import (
        build_adaptive_scan_setup,
        run_adaptive_scan_campaign,
    )
    from pluto_plus.adaptive_scan_shadow import AdaptiveScanMode
    from pluto_plus.models import GainMode

    if survey_selection is not None:
        require_fresh(survey_selection)
    if dispatch_guard is not None:
        dispatch_guard()
    if sustainable_revisit and (
        not 2 <= duration <= 300
        or tight_revisit
        or survey_selection is not None
        or gain_mode != "slow_attack"
    ):
        raise ValueError("paced 20/25 MS/s capture requires a 2–300 s manual-channel slow-AGC run")
    if high_xyz and (
        not 2 <= duration <= 300
        or tight_revisit
        or survey_selection is not None
        or gain_mode != "slow_attack"
    ):
        raise ValueError("high XYZ requires a 2–300 s manual-channel slow-AGC run")
    rf = capture_plan(
        channel,
        rate,
        profiles,
        tuning_offset_hz,
        x_prefix,
        z_velocity,
        id_marker_shift,
        wide_marker_band,
        paired_axes,
        sustainable_revisit,
        high_xyz,
    )
    if tight_revisit and (
        channel != 2
        or rate != OPERATOR_RATE
        or not wide_marker_band
        or not id_marker_shift
        or profiles != STAGES["xyz"]
        or gain_mode != "slow_attack"
        or x_prefix
        or tuning_offset_hz
        or (
            survey_selection is not None
            and (
                survey_selection.get("selection_basis") != TIGHT_SELECTION
                or duration != TIGHT_SECONDS
            )
        )
    ):
        raise ValueError(
            "tight revisit requires the manual-channel shifted CH2 15/13.5 MHz slow-AGC plan"
        )
    if survey_selection is not None and (
        profiles != STAGES["xyz"]
        or z_velocity
        or (id_marker_shift and not tight_revisit)
        or survey_selection.get("followup_plan")
        != survey_plan(channel, rate, tight_revisit=tight_revisit)
    ):
        raise ValueError("selected survey plan differs from requested capture")
    directory.mkdir(exist_ok=False)
    if survey_selection is not None:
        (directory / "survey-selection.json").write_text(
            json.dumps(survey_selection, indent=2) + "\n"
        )
    nominal, offsets = rf.nominal_hz, rf.offsets_hz
    wide = rate != RATE
    width, dwell, rx_mask = rf.width, rf.dwell_ms, rf.rx_mask
    unique = tuple(dict.fromkeys(rf.requested_hz))
    raster = dict(zip(unique, fixed_raster(unique), strict=True))
    frequencies = tuple(raster[f] for f in rf.requested_hz)
    transition_ms, revisit_ms = 20, 1000 if x_prefix else 2000
    if tight_revisit:
        revisit_ms = TIGHT_REVISIT_MS
    if sustainable_revisit:
        transition_ms, revisit_ms = PACED_TRANSITION_MS, PACED_REVISIT_MS
    if high_xyz:
        transition_ms, revisit_ms = 25, 960
    setup = build_adaptive_scan_setup(
        session=secrets.randbits(63) or 1,
        generation=secrets.randbits(63) or 1,
        seed=secrets.randbits(32) or 1,
        source_rate_hz=rate,
        analog_bandwidth_hz=width,
        duration_ms=round(duration * 1000),
        dwell_ms=dwell,
        frequencies_hz=frequencies,
        baseline_weights=(1,) * len(profiles),
        analysis_digest=hashlib.sha256(
            f"leo-research-xyz-fixed-policy-{dwell}ms".encode()
        ).digest(),
        transition_budget_ms=transition_ms,
        maximum_revisit_ms=revisit_ms,
        rx_mask=rx_mask,
        variable_dwell=not wide and not high_xyz,
    )
    total = 0
    with (directory / "capture.jsonl").open("x") as stream:

        def save(**row):
            stream.write(json.dumps(row, default=lambda x: str(x)) + "\n")
            stream.flush()

        def store(visit):
            nonlocal total
            row = visit.record
            index = row.target
            samples = row.valid_end - row.valid_start
            if row.result is not VisitResult.COMPLETE or row.missing_samples_before:
                save(event="discarded", receipt=asdict(row))
                return
            if (
                len(visit.iq) != 4 * rx_mask.bit_count() * samples
                or frequencies[index] != row.frequency_hz
            ):
                raise ValueError("sample geometry differs from the device receipt")
            axis = profiles[index]
            name = f"{row.visit:04d}-ch{channel}-{axis}.ci16"
            with (directory / name).open("xb") as out:
                out.write(visit.iq)
            save(
                event="capture",
                channel=channel,
                axis=None if axis == "id" else axis,
                profile="id" if axis == "id" else "axis",
                path=name,
                capture_id=name.removesuffix(".ci16"),
                samples=samples,
                nominal_if_hz=nominal[index],
                tuning_offset_hz=offsets[index],
                requested_if_hz=frequencies[index],
                observed_if_hz=row.frequency_hz,
                first_sample_counter=row.valid_start,
                last_sample_counter_exclusive=row.valid_end,
                host_delivery_ns=time.time_ns(),
                sha256=hashlib.sha256(visit.iq).hexdigest(),
                receipt=asdict(row),
            )
            total += 1

        def bracket(before_ns, before_mono, after_ns, after_mono):
            save(
                event="session_begin",
                host_before_ns=before_ns,
                host_after_ns=after_ns,
                host_before_monotonic_ns=before_mono,
                host_after_monotonic_ns=after_mono,
            )

        save(
            event="setup",
            profiles=profiles,
            nominal_targets_hz=nominal,
            verified_targets_hz=frequencies,
            requested_gain_mode=gain_mode,
            requested_manual_gain_db=gain if gain_mode == "manual" else None,
            setup=asdict(setup),
        )
        # Request the longer dwell on each tuning. These feedback labels
        # configure capture time and provide no RF detection evidence.
        if survey_selection is not None:
            require_fresh(survey_selection)
        options = {}
        if dispatch_guard is not None:
            from pluto_plus.adaptive_scan_client import AdaptiveScanClient

            options["client_factory"] = checked_start(AdaptiveScanClient, dispatch_guard)
        result = run_adaptive_scan_campaign(
            URI,
            SERIAL,
            setup,
            lambda _: ScanOutcome.ACTIVE,
            mode=AdaptiveScanMode.ADAPTIVE,
            manual_gain_db=gain,
            gain_mode=GainMode(gain_mode),
            # The kernel queue must hold a 360 ms visit plus a split block
            # and reserve headroom. Use the established v3 DMA geometry.
            samples_per_block=1_000_000,
            feedback_period_visits=1,
            visit_sink=store,
            session_clock_sink=bracket,
            counter_clock_sink=lambda evidence: save(
                event="utc_counter", evidence=evidence.model_dump(mode="json")
            ),
            failure_sink=lambda document: save(event="failure", diagnostic=document),
            **options,
        )
        save(
            event="terminal",
            configured=asdict(result.preparation.configured),
            restoration=asdict(result.restoration),
            terminal=asdict(result.terminal),
            buffers=total,
        )
        if result.terminal.error or not total:
            raise RuntimeError("counter campaign did not deliver complete windows")


def parse_arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path, nargs="?")
    channel = p.add_mutually_exclusive_group()
    channel.add_argument("--channel", type=int, choices=(1, 2, 3, 4, 7))
    channel.add_argument(
        "--from-survey",
        metavar="RECORDING_ID",
        help="Select the channel from the named folded XYZ survey, or latest.",
    )
    channel.add_argument(
        "--from-survey-tail",
        type=Path,
        metavar="SEALED_RECORDING",
        help="Select from the last eight sweeps on staging or RAID.",
    )
    p.add_argument(
        "--fallback-channel",
        type=int,
        choices=(1, 2),
        help="Explore a preselected channel if the fresh verified tail abstains.",
    )
    p.add_argument("--bulk-root", type=Path, default=Path("/srv/bulk/leo"))
    p.add_argument("--plan-only", action="store_true", help="Print plans without a capture.")
    p.add_argument("--seconds", type=float, default=15)
    p.add_argument("--gain", type=float, choices=(30, 40), default=40)
    p.add_argument(
        "--gain-mode",
        choices=("manual", "slow_attack"),
        help="FW 0.64 adaptive scan modes. Use the fixed dwell recorder for fast_attack.",
    )
    p.add_argument("--tuning-offset-hz", type=int, default=0)
    p.add_argument("--stage", choices=tuple(STAGES), default="xyz")
    p.add_argument(
        "--id-marker-shift",
        action="store_true",
        help="Move only the manual-channel 15 MS/s ID tuning up nine OFDM bins.",
    )
    p.add_argument(
        "--paired-axes",
        action="store_true",
        help="Use CH2 paired-coordinate IFs at 25 MS/s, 22.5 MHz and 180 ms dwells.",
    )
    p.add_argument(
        "--tight-revisit",
        action="store_true",
        help=(
            "Use the CH2 shifted-ID slow-AGC plan at 15/13.5 MHz "
            "and request a 1120 ms maximum revisit."
        ),
    )
    p.add_argument(
        "--rate", choices=(RATE, 15_000_000, 20_000_000, 25_000_000, 30_720_000), type=int
    )
    args = p.parse_args(argv)
    if args.tight_revisit:
        if (
            args.from_survey
            or args.from_survey_tail
            or args.channel not in (None, 2)
            or args.rate not in (None, OPERATOR_RATE)
            or args.gain_mode not in (None, "slow_attack")
            or args.stage != "xyz"
            or args.paired_axes
            or args.tuning_offset_hz
        ):
            p.error("--tight-revisit requires the shifted CH2 15/13.5 MHz slow-AGC plan")
        args.rate, args.gain_mode, args.id_marker_shift = OPERATOR_RATE, "slow_attack", True
    args.gain_mode = args.gain_mode or ("slow_attack" if args.paired_axes else "manual")
    if args.fallback_channel is not None and not args.from_survey_tail:
        p.error("--fallback-channel requires --from-survey-tail")
    if not args.directory and not args.plan_only:
        p.error("a new recording directory is required for capture")
    if args.plan_only and not (args.from_survey or args.from_survey_tail):
        p.error("--plan-only requires --from-survey or --from-survey-tail")
    if args.from_survey or args.from_survey_tail:
        args.rate = LEGACY_SURVEY_RATE if args.rate is None else args.rate
        if args.rate not in SURVEY_RATES or args.stage != "xyz" or args.tuning_offset_hz:
            p.error("the survey follow-up supports 15 or 20 MS/s with its ID/X/Y/Z tuning plan")
    else:
        args.channel = 2 if args.channel is None else args.channel
        args.rate = (25_000_000 if args.paired_axes else RATE) if args.rate is None else args.rate
    if args.paired_axes or args.rate == 25_000_000:
        if args.from_survey or args.from_survey_tail or args.gain_mode != "slow_attack":
            p.error("the paired-axis study uses manual CH2 selection and slow_attack AGC")
        try:
            capture_plan(
                args.channel,
                args.rate,
                STAGES[args.stage],
                args.tuning_offset_hz,
                args.stage == "id-x-prefix",
                id_marker_shift=args.id_marker_shift,
                paired_axes=args.paired_axes,
            )
        except ValueError as error:
            p.error(str(error))
    if args.id_marker_shift and (
        args.from_survey or args.from_survey_tail or args.rate != OPERATOR_RATE
    ):
        p.error("--id-marker-shift requires a manual channel at 15 MS/s")
    max_seconds = (
        180
        if args.stage == "id-x-prefix"
        else (120 if args.paired_axes or args.tight_revisit else 65)
    )
    if not 2 <= args.seconds <= max_seconds:
        p.error(f"choose a bounded campaign of 2–{max_seconds} seconds")
    if abs(args.tuning_offset_hz) > 1_000_000:
        p.error("tuning offset must be within 1 MHz")
    if args.rate != RATE and (args.tuning_offset_hz or args.stage == "id-x-prefix"):
        p.error("wide profiles use their rate-specific coordinate tunings")
    return args


def survey_decision(store, identifier, clock=time.time_ns, *, rate=LEGACY_SURVEY_RATE):
    from survey_followup import choose

    if identifier == "latest":
        items = store.page(limit=100)["items"]
        if not items:
            return dict(status="abstain", reason="no published survey", selected_channel=None)
        identifier = max(items, key=lambda x: x["started_utc_ns"])["recording_id"]
    report = store.detail(identifier)
    return with_followup_plan(choose(report, identifier, clock(), rate=rate), rate)


def survey_plan(channel, rate, *, tight_revisit=False):
    if tight_revisit and (channel, rate) != (2, OPERATOR_RATE):
        raise ValueError("the tight-revisit plan requires CH2 at 15 MS/s")
    rf = capture_plan(channel, rate, id_marker_shift=tight_revisit, wide_marker_band=tight_revisit)
    result = dict(
        channel=channel,
        source_rate_hz=rate,
        analog_bandwidth_hz=rf.width,
        native_rx=[i for i in (0, 1) if rf.rx_mask & (1 << i)],
        dwell_ms=rf.dwell_ms,
        profiles=list(STAGES["xyz"]),
        target_if_hz=list(rf.requested_hz),
        if_authority="planned before the capture helper verifies exact receiver raster/readback",
    )
    if tight_revisit:
        result.update(
            maximum_revisit_ms=TIGHT_REVISIT_MS,
            duration_ms=1000 * TIGHT_SECONDS,
            transition_budget_ms=20,
            gain_mode="slow_attack",
            lnb_supply="operator-set 13 V, unmetered",
        )
    return result


def with_followup_plan(decision, rate=LEGACY_SURVEY_RATE):
    channel = decision.get("selected_channel") or decision.get("historical_channel")
    if channel:
        decision["followup_plan"] = survey_plan(channel, rate)
    return decision


def require_fresh(selection, clock=time.time_ns, monotonic=time.monotonic_ns):
    now, mono = clock(), monotonic()
    if (
        selection["status"] != "ready"
        or now > selection["evidence_expires_utc_ns"]
        or now < selection.get("ready_since_utc_ns", 0)
        or mono < selection.get("ready_since_monotonic_ns", 0)
        or (
            "evidence_expires_monotonic_ns" in selection
            and mono > selection["evidence_expires_monotonic_ns"]
        )
    ):
        raise ValueError("follow-up requires a fresh, clock-bound survey decision")


def check_dispatch(control, selection):
    if not control.read()["enabled"]:
        raise ValueError("rooftop XYZ schedule is paused")
    require_fresh(selection)


def checked_start(client_type, guard):
    class CheckedStart(client_type):
        def start(self, *args, **kwargs):
            # PPU has prepared the radio. Recheck immediately before OPENM.
            guard()
            return super().start(*args, **kwargs)

    return CheckedStart


STATION_LOCK = Path("/run/leo-adaptive-pipeline.lock")


def main(argv=None, *, additional_dispatch_guard=None, decision_sink=None):
    args = parse_arguments(argv)
    selection = None
    guard = None
    if args.from_survey or args.from_survey_tail:
        if args.from_survey_tail:
            from leo.storage.xyz_schedule import XyzScheduleControl
            from survey_tail import decide, run_tail

            control = XyzScheduleControl(args.bulk_root)
            if not args.plan_only and not control.read()["enabled"]:
                raise SystemExit("follow-up abstained: rooftop XYZ schedule is paused")
            report = run_tail(args.from_survey_tail)
            selection = with_followup_plan(
                decide(
                    report,
                    utc_ns=time.time_ns(),
                    mono_ns=time.monotonic_ns(),
                    rate=args.rate,
                    fallback_channel=args.fallback_channel,
                ),
                args.rate,
            )

            def guard():
                if additional_dispatch_guard:
                    additional_dispatch_guard()
                check_dispatch(control, selection)
        else:
            from leo.storage.xyz_scan import XyzScanStore

            selection = survey_decision(
                XyzScanStore(args.bulk_root), args.from_survey, rate=args.rate
            )
        print(json.dumps(selection, indent=2), flush=True)
        if decision_sink:
            decision_sink(selection)
        if args.plan_only:
            return
        if selection["status"] != "ready":
            raise SystemExit("follow-up abstained: " + selection["reason"])
        args.channel = selection["selected_channel"]
    with STATION_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.from_survey_tail:
                raise SystemExit("follow-up deferred: station radio lock is busy") from None
            raise
        capture(
            args.directory,
            args.channel,
            args.seconds,
            args.gain,
            args.tuning_offset_hz,
            STAGES[args.stage],
            x_prefix=args.stage == "id-x-prefix",
            rate=args.rate,
            gain_mode=args.gain_mode,
            survey_selection=selection,
            dispatch_guard=guard,
            **({"id_marker_shift": True} if args.id_marker_shift else {}),
            **({"paired_axes": True} if args.paired_axes else {}),
            **({"tight_revisit": True, "wide_marker_band": True} if args.tight_revisit else {}),
        )


if __name__ == "__main__":
    main()
