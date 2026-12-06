"""Rooftop .20 dual-receiver Fast Lock settings for ADAPTID04."""

from __future__ import annotations

from dataclasses import asdict

from leo.acquisition.adaptive_id import BLOCK_MS, RATE, WIDTH, frequencies
from leo.acquisition.starlink_tuning import STARLINK_LNB_LO_HZ
from leo.scanner.continuous_window import ContinuousWindowConfiguration
from leo.scanner.short_window import RfMappingAuthority, ShortWindowTarget

HOST = "192.168.1.20"
SERIAL = "1040005e0b100007100010000bf33a5d4d"
GAIN_DB = 32

# Exact synthesizer readbacks on this receiver for the nominal CH1–4 settings.
# Fast Lock requires exact integer-Hz profile readback on each recall.
QUALIFIED_IF_HZ = (
    (959_687_498, 1_058_476_562),
    (1_209_687_498, 1_308_476_562),
    (1_459_687_498, 1_558_476_562),
    (1_709_687_500, 1_808_476_560),
)


def capture_plan():
    nominal = frequencies("1-4", "lower")
    targets = []
    slots = []
    for ch, applied in enumerate(QUALIFIED_IF_HZ, 1):
        for role, hz in zip(("edge", "id"), applied, strict=True):
            requested = nominal[ch][role]
            if abs(requested - hz) > 2:
                raise ValueError(f"nominal CH{ch} {role} moved from its qualified tuning")
            label = "lower" if role == "edge" else "id"
            slots.append(
                dict(
                    slot=len(targets),
                    channel=ch,
                    role=role,
                    nominal_if_hz=requested,
                    profile_if_hz=hz,
                )
            )
            targets.append(
                ShortWindowTarget(
                    f"ch{ch}-{label}-lo{STARLINK_LNB_LO_HZ}",
                    hz,
                    rf_center_hz=hz + STARLINK_LNB_LO_HZ,
                    lnb_lo_hz=STARLINK_LNB_LO_HZ,
                    channel=ch,
                    edge="lower" if role == "edge" else None,
                    rf_mapping_authority=RfMappingAuthority.HYPOTHESIS,
                )
            )
    config = ContinuousWindowConfiguration(
        targets=tuple(targets),
        sample_rate_hz=RATE,
        receiver_ids=(0, 1),
        gain_db=GAIN_DB,
        transition_budget_ms=BLOCK_MS,
        window_ms=BLOCK_MS,
    )
    return config, slots


def preparation_receipt(prep, config):
    """Check the applied settings before allowing a START command."""
    settings = prep.configured
    if (
        prep.serial != SERIAL
        or prep.setup.rx_mask != 3
        or (settings.sample_rate_hz, settings.bandwidth_hz) != (RATE, WIDTH)
        or tuple(settings.channels) != config.receiver_ids
        or tuple(settings.gain_modes) != ("manual", "manual")
        or tuple(settings.gain_db) != (GAIN_DB, GAIN_DB)
    ):
        raise ValueError("ADAPTID04 receiver identity, layout, filters, rate or gains changed")
    profiles = prep.setup.targets
    if len(profiles) != len(config.targets) or any(
        (p.channel, p.profile, p.frequency_hz) != (slot, slot, t.if_center_hz)
        or not p.profile_crc32
        for slot, (p, t) in enumerate(zip(profiles, config.targets, strict=True))
    ):
        raise ValueError("ADAPTID04 prepared profile table differs from the qualified sequence")
    return dict(
        serial=prep.serial,
        original=asdict(prep.original),
        configured=asdict(settings),
        original_kernel_buffers=prep.original_kernel_buffers,
        configured_kernel_buffers=prep.configured_kernel_buffers,
        prepared_profiles=[asdict(profile) for profile in profiles],
    )


def write_exact(write, read, target):
    """Resolve AD9361 PLL quantization with the qualified Fastscan write bracket."""
    for step in range(17):
        for offset in (0,) if step == 0 else (-step, step):
            write(target + offset)
            observed = round(read())
            if observed == target:
                return
    raise RuntimeError(f"Cannot obtain exact LO readback {target}; observed {observed}")


def exact_radio_factory(uri, serial):
    from pluto_plus.hardware.iio import IioRadioDevice
    from pluto_plus.hardware.preflight import verify_metadata_runtime
    from pluto_plus.setup_profiles import AD9361_2R2T_TARGET_PROFILE

    if uri != f"ip:{HOST}" or serial != SERIAL:
        raise ValueError("ADAPTID04 requires rooftop .20 and its configured serial")
    verify_metadata_runtime(3)

    class ExactRadio(IioRadioDevice):
        def write_center_frequency_bufferless(self, frequency):
            write_exact(
                super().write_center_frequency_bufferless,
                self.read_center_frequency,
                round(frequency),
            )

    radio = ExactRadio(
        uri, serial=serial, radio_id=serial, expected_metadata_abi=3, require_idle_tandem_owner=True
    )
    radio.configure_rx_layout(AD9361_2R2T_TARGET_PROFILE.rx_layout_expectation)
    return radio
