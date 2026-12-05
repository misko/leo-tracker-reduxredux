import csv
import hashlib
import io
import json
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from leo.api.app import create_app
from leo.api.production import ProductionSettings, create_production_app
from leo.contracts import rooftop_los_metrics as los
from leo.contracts.digests import canonical_digest
from leo.contracts.rooftop_ground_tracks import parent_seal_hash
from leo.presentation.fixtures import build_fixture_repository
from leo.storage.minute_bursts import MinuteBurstStore

ID = "20261129T180103Z-01"


def donor_window(
    root,
    index,
    *,
    word=None,
    selected=0x8011,
    storage="sealed",
    channel=2,
    orbit="unique_visible",
    add_clock=False,
    control_match=False,
    guided_only=False,
    iq_group=None,
    disagree_halves=False,
    partial=None,
):
    cycle = ID[:-3]
    key = f"{cycle}-{index:02d}"

    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()

    manifest = digest(key)
    iq = [digest(f"{iq_group or key}/{i}") for i in range(8)]
    actual = 1_328_046_875 + (channel - 2) * 250_000_000
    publish_state(
        root,
        key,
        "verified",
        capture_manifest_sha256=manifest,
        cycle_id=cycle,
        window_index=index,
        planned_channel=2,
    )
    save(
        root,
        f"recordings/{key}/verified.json",
        dict(
            source_capture_sha256=manifest,
            verified=True,
            iq_sha256=iq,
            frames=8,
            sample_rate_hz=60_000_000,
            actual_if_hz=actual,
            rf_bandwidth_hz=56_000_000,
            samples_per_rx=12_000_000,
            iq_bytes=48_000_000,
            gain_mode="manual",
            witness={"iq_file": "frame-0008.ci16"},
        ),
    )
    identity = dict(
        status="accepted" if word is not None else "abstain",
        low16=word,
        low15=word & 0x7FFF if word is not None else None,
    )
    if partial is not None:
        identity.update(status="low15_only", low15=partial, low16=None)
    clock = dict(
        clock=1,
        id_decision=identity["status"],
        confirmed_id=word,
        low15=identity["low15"],
        eligible_frames=27,
    )
    signs = [-0.5 if (selected >> b) & 1 else 0.5 for b in range(16)]
    arms = [signs, signs if control_match else [0] * 16, [0] * 16, [0] * 16]
    evidence = dict(
        schema="leo.rooftop-donor-clock/v1",
        burst=key,
        clock=1,
        channel=channel,
        manifest_sha256=manifest,
        iq_sha256=iq,
        eligible_frames=27,
        half_counts=[14, 13],
        placements=["target", "following_symbol", "displaced_342us", "displaced_620us"],
        half_signs=[arms, [[-signs[0], *signs[1:]], *arms[1:]] if disagree_halves else arms],
    )
    product = dict(
        schema="leo.rooftop-donor-evidence/v1",
        manifest_sha256=manifest,
        channel=channel,
        clocks=[dict(clock=1, origin="strict", identity=identity, evidence=evidence)],
        orbit_by_word={
            str(selected): dict(status=orbit, norad=12345, catalog_sha256=digest("catalog"))
        },
    )
    report = dict(
        source=dict(manifest_sha256=manifest, iq_sha256=iq, center_hz=actual),
        status="measured",
        clocks=[clock],
        confirmed_ids=[word] if word is not None else [],
        artifacts=[],
    )
    if guided_only:
        report["donor_context"] = dict(status="confirmed_donor_guided", guided_id=selected)
    if add_clock:
        report["recovery"] = dict(
            clocks=[dict(clock=2, origin="folded", pooled_id=selected, conflicting_ids=False)]
        )
    seal = {}
    if storage == "sealed":
        raw = json.dumps(product).encode()
        name = "donor-evidence.json"
        seal[name] = save(root, f"reports/{key}/{name}", raw)
        report["artifacts"].append(
            dict(name=name, kind="json", sha256=seal[name], byte_count=len(raw))
        )
    seal["summary.json"] = save(root, f"reports/{key}/summary.json", report)
    save(root, f"reports/{key}/sha256.json", seal)
    if storage in ("supplement", "spoof"):
        canonical = json.dumps(
            product, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        save(
            root,
            f"reports/.donor-id-v1/{key}.json",
            dict(
                schema="leo.rooftop-donor-supplement/v1",
                summary_sha256=seal["summary.json"],
                evidence_sha256=hashlib.sha256(canonical).hexdigest()
                if storage == "supplement"
                else digest("spoof"),
                evidence=product,
            ),
        )
    return key, manifest


def layout_window(
    root,
    index,
    *,
    candidate=0x8011,
    mask=65535,
    veto=False,
    orbit="unique_visible",
    norad=12345,
    bad_halves=False,
    bad_seal=False,
    site_sha="a" * 64,
    **kwargs,
):
    key, manifest = donor_window(root, index, **kwargs)
    base = root / "reports" / key
    summary = json.loads((base / "summary.json").read_bytes())
    summary["source"]["sample_rate_hz"] = 60_000_000
    seal = json.loads((base / "sha256.json").read_bytes())
    name = "clock-01-layout-id.json"
    controls = {
        "following_symbol": candidate if veto else None,
        "displaced_342us": None,
        "displaced_620us": None,
    }
    compact = dict(
        method="opposite-parity-layout-id-v1",
        frames=32,
        halves=6,
        tested_mask=hex(mask),
        ones=hex(candidate & mask),
        consistent_bits=mask.bit_count(),
        word=candidate if mask == 65535 and not veto else None,
        control_veto=veto,
        controls=controls,
        artifact=name,
        orbit=dict(
            status=orbit,
            norad=norad,
            catalog_sha256="c" * 64,
            station_sha256=site_sha,
            collected_utc_ns=12,
            before_arm_utc_ns=15,
            after_close_utc_ns=20,
        )
        if not veto
        else None,
    )
    recovery = summary.setdefault("recovery", {}).setdefault("clocks", [])
    recovery.append(dict(clock=1, origin="strict", layout_id=compact))
    halves = []
    for seed in range(3):
        shuffled = random.Random(seed).sample(range(32), 32)
        halves.extend((shuffled[:16], shuffled[16:]))
    if bad_halves:
        halves[3] = halves[2]
    methods = []
    for arm, value in {"target": candidate, **controls}.items():
        arm_mask = mask if arm == "target" else (65535 if value is not None else 0)
        ones = (value or 0) & arm_mask
        signs = [
            [
                (-1 if ones & (1 << i) else 1) if arm_mask & (1 << i) else (-1) ** h
                for i in range(16)
            ]
            for h in range(6)
        ]
        methods.append(
            dict(
                method="layouts",
                arm=arm,
                mask=arm_mask,
                ones=ones,
                bits=arm_mask.bit_count(),
                word=ones if arm_mask == 65535 else None,
                half_signed_evidence=signs,
            )
        )
    doc = dict(
        schema="leo.rooftop-layout-id/v1",
        burst=key,
        clock=1,
        channel=kwargs.get("channel", 2),
        manifest_sha256=manifest,
        iq_sha256=summary["source"]["iq_sha256"],
        rf_center_hz=summary["source"]["center_hz"],
        sample_rate_hz=60_000_000,
        summary=compact,
        half_slots=halves,
        methods=methods,
    )
    raw = json.dumps(doc).encode()
    sha = save(root, f"reports/{key}/{name}", raw)
    summary["artifacts"].append(dict(name=name, sha256=sha, byte_count=len(raw), kind="json"))
    seal[name] = "d" * 64 if bad_seal else sha
    seal["summary.json"] = save(root, f"reports/{key}/summary.json", summary)
    save(root, f"reports/{key}/sha256.json", seal)
    return key


@pytest.mark.parametrize(
    ("opts", "status"),
    [
        ({}, "orbit_corroborated_pair"),
        ({"veto": True}, "control_veto"),
        ({"orbit": "unavailable"}, "rf_only_pair"),
        ({"orbit": "ambiguous"}, "orbit_conflict"),
        ({"norad": 54321}, "orbit_conflict"),
        ({"site_sha": "e" * 64}, "orbit_conflict"),
        ({"site_sha": None}, "rf_only_pair"),
        ({"partial": 12}, "clock_conflict"),
        ({"add_clock": True}, "clock_conflict"),
        ({"word": 123}, "clock_conflict"),
        ({"channel": 3}, None),
        ({"mask": 32767}, None),
        ({"candidate": 33}, None),
        ({"bad_halves": True}, None),
        ({"bad_seal": True}, None),
        ({"iq_group": ID}, None),
    ],
)
def test_verified_independent_layout_words_are_separate_optional_evidence(tmp_path, opts, status):
    first = layout_window(tmp_path, 1)
    store = MinuteBurstStore(tmp_path)
    assert not store.detail(first)["donor_context"].get("layout_id_pairs")
    second = layout_window(tmp_path, 2, **opts)
    for key in (first, second):
        context = store.detail(key)["donor_context"]
        pairs = context.get("layout_id_pairs", [])
        assert [p["status"] for p in pairs] == ([status] if status else [])
        if pairs:
            p = pairs[0]
            assert (
                p["local"]["burst"] == key
                and p["word"] == 0x8011
                and p["local"]["half_sizes"] == [16] * 6
            )
            assert p["norad"] == (12345 if p["orbit_match"] else None)
    assert not store.detail(first)["report"]["confirmed_ids"]


def test_third_gated_identity_vetoes_only_the_pooled_layout_association(tmp_path):
    first = layout_window(tmp_path, 1)
    layout_window(tmp_path, 2)
    donor_window(tmp_path, 3, word=1128)
    ctx = MinuteBurstStore(tmp_path).detail(first)["donor_context"]
    assert ctx["layout_id_pairs"][0]["status"] == "cohort_conflict"
    assert (
        ctx["layout_id_pairs"][0]["third_window_ids"] == [1128]
        and ctx["donors"][0]["low16"] == 1128
    )


def joint_window(root, index, *, corrupt=None, primary_full=False, **kwargs):
    word = 0x8011
    old_mask = 0xFFFF if primary_full else 0xFFEF
    key = layout_window(root, index, candidate=word, mask=old_mask, **kwargs)
    folder = root / "reports" / key
    report = json.loads((folder / "summary.json").read_bytes())
    seal = json.loads((folder / "sha256.json").read_bytes())
    clock = report["recovery"]["clocks"][0]
    orig = clock["layout_id"]
    name = "clock-01-joint-id.json"
    old_ledger = json.loads((folder / orig["artifact"]).read_bytes())
    summary = dict(
        orig,
        method="full-word-layout-id-v1",
        tested_mask="0xffff",
        ones=hex(word),
        consistent_bits=16,
        word=word,
        artifact=name,
        plot=name.replace(".json", ".png"),
        previous_mask=hex(old_mask),
        added_mask=hex(0xFFFF ^ old_mask),
        min_added_margin=3.0,
    )
    arms = ["target", *orig["controls"]]
    signs = [-2 if word & 1 << i else 2 for i in range(16)]
    methods = [
        dict(
            method="joint",
            arm=arm,
            mask=65535 if i == 0 else 0,
            ones=word if i == 0 else 0,
            bits=16 if i == 0 else 0,
            word=word if i == 0 else None,
            half_signed_evidence=[list(signs if i == 0 else [0] * 16) for _ in range(6)],
        )
        for i, arm in enumerate(arms)
    ]
    direct = [[[3.0 if i == 0 else 0.0 for _ in range(16)] for i in range(4)] for _ in range(6)]
    doc = dict(
        old_ledger,
        schema="leo.rooftop-joint-id/v1",
        summary=summary,
        previous_artifact=orig["artifact"],
        methods=methods,
        direct_evidence=direct,
        direct_arms=arms,
    )
    if corrupt == "prior_sign":
        orig["ones"] = "0x1"
    if corrupt == "complement":
        summary["added_mask"] = "0x20"
    if corrupt == "marginal_sign":
        methods[0]["half_signed_evidence"][5][4] = 2
    if corrupt == "direct_target":
        direct[0][0][0] = 0
    if corrupt == "control_at_added":
        direct[4][2][4] = 3.0
    if corrupt == "nonfinite":
        direct[4][3][7] = float("nan")
    if corrupt == "margin":
        summary["min_added_margin"] = 4.0
    if corrupt == "wrong_half_slots":
        doc["half_slots"] = [list(reversed(h)) for h in old_ledger["half_slots"]]
    if corrupt == "prior_seal":
        seal[orig["artifact"]] = "0" * 64
    if corrupt == "controls":
        methods[-1]["word"] = word
    if corrupt == "shape":
        direct[0][2].pop()
    if corrupt in (
        "old_control",
        "old_half_sign",
        "old_control_sign",
        "old_missing_ledger",
        "cloned_partitions",
    ):
        if corrupt == "old_control":
            orig["controls"]["following_symbol"] = word
        elif corrupt == "old_half_sign":
            old_ledger["methods"][0]["half_signed_evidence"][0][0] = 3
        elif corrupt == "old_control_sign":
            old_ledger["methods"][1]["half_signed_evidence"] = [list(signs) for _ in range(6)]
        elif corrupt == "old_missing_ledger":
            old_ledger.pop("methods")
        elif corrupt == "cloned_partitions":
            old_ledger["half_slots"] = doc["half_slots"] = old_ledger["half_slots"][:2] * 3
        old_ledger["summary"] = orig
        old_bytes = json.dumps(old_ledger).encode()
        old_sha = save(root, f"reports/{key}/{orig['artifact']}", old_bytes)
        seal[orig["artifact"]] = old_sha
        a = next(a for a in report["artifacts"] if a["name"] == orig["artifact"])
        a.update(sha256=old_sha, byte_count=len(old_bytes))
    clock["joint_id"] = summary
    raw = json.dumps(doc).encode()
    sha = save(root, f"reports/{key}/{name}", raw)
    report["artifacts"].append(dict(name=name, sha256=sha, byte_count=len(raw), kind="json"))
    seal[name] = sha
    seal["summary.json"] = save(root, f"reports/{key}/summary.json", report)
    save(root, f"reports/{key}/sha256.json", seal)
    return key


@pytest.mark.parametrize("peer_is_joint", [False, True])
def test_joint_endpoint_corroborates_other_recording_and_preserves_primary(tmp_path, peer_is_joint):
    a = joint_window(tmp_path, 1)
    b = (joint_window if peer_is_joint else layout_window)(tmp_path, 2)
    store = MinuteBurstStore(tmp_path)
    for burst in (a, b):
        detail = store.detail(burst)
        (p,) = detail["donor_context"]["layout_id_pairs"]
        assert p["word"] == 0x8011 and p["status"] == "orbit_corroborated_pair"
        assert p["local"]["burst"] == burst and p["peer"]["burst"] != burst
        for end in ("local", "peer"):
            method = (
                "full-word-layout-id-v1"
                if peer_is_joint or p[end]["burst"] == a
                else "opposite-parity-layout-id-v1"
            )
            assert p[end]["method"] == method
        c = detail["report"]["recovery"]["clocks"][0]
        assert c["layout_id"]["consistent_bits"] == (15 if burst == a or peer_is_joint else 16)
        assert not detail["confirmed_ids"] and not detail["donor_context"]["donors"]


@pytest.mark.parametrize(
    "corrupt",
    [
        "prior_sign",
        "complement",
        "marginal_sign",
        "direct_target",
        "control_at_added",
        "nonfinite",
        "margin",
        "wrong_half_slots",
        "prior_seal",
        "controls",
        "shape",
        "old_control",
        "old_half_sign",
        "old_control_sign",
        "old_missing_ledger",
        "cloned_partitions",
    ],
)
def test_invalid_joint_endpoint_is_withheld(tmp_path, corrupt):
    a = joint_window(tmp_path, 1, corrupt=corrupt)
    b = layout_window(tmp_path, 2)
    store = MinuteBurstStore(tmp_path)
    for burst in (a, b):
        d = store.detail(burst)
        assert not d["donor_context"].get("layout_id_pairs")
        if burst == a:
            assert "joint_id" not in d["recovery"]["clocks"][0]
            assert "joint_id" not in d["report"]["recovery"]["clocks"][0]


def test_complete_original_wins_and_disjoint_iq_still_required(tmp_path):
    a = joint_window(tmp_path, 1, primary_full=True)
    b = joint_window(tmp_path, 2)
    store = MinuteBurstStore(tmp_path)
    d = store.detail(a)
    assert "joint_id" not in d["recovery"]["clocks"][0]
    assert (
        d["donor_context"]["layout_id_pairs"][0]["local"]["method"]
        == "opposite-parity-layout-id-v1"
    )
    joint_window(tmp_path, 2, iq_group=a)
    assert not store.detail(b)["donor_context"].get("layout_id_pairs")


@pytest.mark.parametrize("corrupt", [None, "control_at_added", "wrong_index"])
@pytest.mark.parametrize("distinct", [False, True])
def test_fullsamp_list_and_detail_require_sealed_primary_and_gated_joint_id(
    tmp_path, corrupt, distinct
):
    burst = joint_window(tmp_path, 1, corrupt=None if corrupt == "wrong_index" else corrupt)
    base = f"reports/{burst}/"
    summary = json.loads((tmp_path / base / "summary.json").read_text())
    seal = json.loads((tmp_path / base / "sha256.json").read_text())
    identity = dict(
        id_word=0x8011,
        id_bits=16,
        status="supplemental_full",
        distinct_aperture=distinct,
        layout_artifact="clock-01-layout-id.json",
        joint_artifact="clock-01-joint-id.json",
    )
    if distinct:
        for kind in ("layout", "joint"):
            name = identity[kind + "_artifact"]
            doc = json.loads((tmp_path / base / name).read_text())
            name = name.replace("clock-01-", "clock-01-fullsamp-")
            doc["summary"]["artifact"] = identity[kind + "_artifact"] = name
            if kind == "joint":
                doc["previous_artifact"] = identity["layout_artifact"]
            raw = json.dumps(doc).encode()
            seal[name] = save(tmp_path, base + name, raw)
            summary["artifacts"].append(
                dict(name=name, kind="json", byte_count=len(raw), sha256=seal[name])
            )
        summary["recovery"]["clocks"][0].pop("joint_id")
    result = dict(
        algorithm_name="FULLSAMP02",
        confirmed_ids=[0x8011],
        clocks=[dict(clock=1, identity=identity, motion={"axes": {}})],
        status="measured",
    )
    index = dict(
        **result,
        schema="leo.rooftop-fullsamp/v1",
        manifest_sha256=summary["source"]["manifest_sha256"],
    )
    if corrupt == "wrong_index":
        index["status"] = "no_clock"
    raw = json.dumps(index).encode()
    seal["fullsamp.json"] = save(tmp_path, base + "fullsamp.json", raw)
    summary["artifacts"].append(
        dict(name="fullsamp.json", kind="json", byte_count=len(raw), sha256=seal["fullsamp.json"])
    )
    summary["fullsamp"] = result
    seal["summary.json"] = save(tmp_path, base + "summary.json", summary)
    save(tmp_path, base + "sha256.json", seal)
    store = MinuteBurstStore(tmp_path)
    if corrupt:
        with pytest.raises(ValueError, match="FULLSAMP"):
            store.page(1, None)
        with pytest.raises(ValueError, match="FULLSAMP"):
            store.detail(burst)
    else:
        assert store.page(1, None)["items"][0]["fullsamp"] == result
        detail = store.detail(burst)
        assert detail["report"]["fullsamp"] == detail["fullsamp"] == result
        assert detail["confirmed_ids"] == []


def test_repeat_pair_is_symmetric_late_and_separate_from_a_third_independent_donor(tmp_path):
    s = MinuteBurstStore(tmp_path)
    a, _ = donor_window(tmp_path, 1, storage="supplement", guided_only=True)
    assert "repeated_pairs" not in s.detail(a)["donor_context"]
    b, _ = donor_window(tmp_path, 2)
    for local, other in ((a, b), (b, a)):
        detail = s.detail(local)
        c = detail["donor_context"]
        assert c["status"] == "not_applicable" and c["guided_id"] is None and c["donors"] == []
        assert detail["confirmed_ids"] == detail["report"]["confirmed_ids"] == []
        (pair,) = c["repeated_pairs"]
        assert pair["status"] == "orbit_corroborated_pair" and pair["word"] == 0x8011
        assert pair["orbit_match"] and not pair["control_veto"] and pair["norad"] == 12345
        assert pair["local"]["burst"] == local and pair["peer"]["burst"] == other
        assert pair["local"]["half_counts"] == [14, 13] and pair["peer"]["weakest_margin"] == 0.5
        assert pair["third_window_ids"] == []
    third, _ = donor_window(tmp_path, 3, word=0x8011)
    c = s.detail(a)["donor_context"]
    assert c["status"] == "confirmed_donor_guided" and c["guided_id"] == 0x8011
    assert c["repeated_pairs"][0]["third_window_ids"] == [0x8011]
    assert "repeated_pairs" not in s.detail(third)["donor_context"]
    donor_window(tmp_path, 3, word=123)
    (pair,) = s.detail(b)["donor_context"]["repeated_pairs"]
    assert (pair["status"], pair["third_window_ids"], pair["orbit_match"]) == (
        "cohort_conflict",
        [123],
        True,
    )


@pytest.mark.parametrize(
    "cfg,expected",
    [
        (dict(control_match=True), "control_veto"),
        (dict(orbit="unavailable"), "rf_only_pair"),
        (dict(orbit="ambiguous"), "orbit_conflict"),
        (dict(selected=0x8010), None),
        (dict(disagree_halves=True), None),
        (dict(channel=3), None),
        (dict(storage="old"), None),
        (dict(add_clock=True), None),
        (dict(word=0x8011), None),
        (dict(partial=18), None),
        (dict(partial=17), "orbit_corroborated_pair"),
        (dict(iq_group="duplicate"), None),
    ],
)
def test_repeat_pair_persisted_vetoes_and_unknowns(tmp_path, cfg, expected):
    s = MinuteBurstStore(tmp_path)
    a, _ = donor_window(tmp_path, 1, iq_group="duplicate")
    b, _ = donor_window(tmp_path, 2, **cfg)
    for burst in (a, b):
        result = s.detail(burst)["donor_context"]
        if expected is None:
            assert "repeated_pairs" not in result
        else:
            (row,) = result["repeated_pairs"]
            assert row["status"] == expected and row["word"] == 0x8011
            if expected == "control_veto":
                assert row["control_veto"] and (
                    row["local"]["placement_words"]["following_symbol"] == 0x8011
                    or row["peer"]["placement_words"]["following_symbol"] == 0x8011
                )


def test_repeat_pair_freezes_strongest_clock_even_when_weaker_clock_agrees(tmp_path, monkeypatch):
    store = MinuteBurstStore(tmp_path)
    a, _ = donor_window(tmp_path, 1)
    b, _ = donor_window(tmp_path, 2)
    read = store._triplet_window

    def two_clocks(cycle, index, channel):
        info, report, product = read(cycle, index, channel)
        if info["burst"] == b:
            report["clocks"].append(dict(report["clocks"][0], clock=2, eligible_frames=31))
            row = json.loads(json.dumps(product["clocks"][0]))
            row["clock"] = row["evidence"]["clock"] = 2
            for half in row["evidence"]["half_signs"]:
                half[0][0] *= -1
            product["clocks"].append(row)
        return info, report, product

    monkeypatch.setattr(store, "_triplet_window", two_clocks)
    assert "repeated_pairs" not in store.detail(a)["donor_context"]
    assert "repeated_pairs" not in store.detail(b)["donor_context"]


def test_donor_detail_sees_later_peers_and_never_promotes_assisted_id(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    key, _ = donor_window(tmp_path, 2, storage="supplement")
    assert (
        http.get(f"{base}/{key}").json()["donor_context"]["reason"]
        == "no_independent_same_channel_donor"
    )
    before, m1 = donor_window(tmp_path, 1, word=0x8011)
    later, m3 = donor_window(tmp_path, 3, word=0x8011, storage="supplement")
    item = http.get(f"{base}/{key}").json()
    c = item["donor_context"]
    assert c["status"] == "confirmed_donor_guided" and c["guided_id"] == 0x8011
    assert c["target_evidence_origin"] == "supplement"
    assert [(r["burst"], r["manifest_sha256"]) for r in c["donors"]] == [(before, m1), (later, m3)]
    assert all(
        r["target_pass"] and not r["control_passes"] and r["orbit_match"] for r in c["decisions"]
    )
    assert item["confirmed_ids"] == item["report"]["confirmed_ids"] == []
    assert all("donor_context" not in p for p in http.get(base).json()["items"])
    donor_window(tmp_path, 3, word=18)
    assert (
        http.get(f"{base}/{key}").json()["donor_context"]["reason"] == "independent_donors_disagree"
    )
    donor_window(tmp_path, 1, storage="legacy", guided_only=True)
    donor_window(tmp_path, 3, word=0x8011, channel=3)
    c = http.get(f"{base}/{key}").json()["donor_context"]
    assert not c["donors"] and c["peers"][1]["status"] == "different_channel"


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"control_match": True}, "failed"),
        ({"orbit": "ambiguous"}, "conflict"),
        ({"add_clock": True}, "conflict"),
        ({"word": 17}, "conflict"),
        ({"word": 0x8011}, "independently_confirmed"),
        ({"storage": "legacy"}, "unavailable"),
        ({"storage": "spoof"}, "unavailable"),
    ],
)
def test_donor_target_gates(tmp_path, kwargs, status):
    key, _ = donor_window(tmp_path, 1, **kwargs)
    donor_window(tmp_path, 2, word=0x8011)
    c = MinuteBurstStore(tmp_path).detail(key)["donor_context"]
    assert c["status"] == status and c["guided_id"] is None


def test_donor_sealed_precedence_and_legacy_orbit_requirement(tmp_path):
    key, _ = donor_window(tmp_path, 1)
    donor_window(tmp_path, 2, word=0x8011, storage="legacy")
    save(tmp_path, f"reports/.donor-id-v1/{key}.json", {"evidence": "malformed"})
    c = MinuteBurstStore(tmp_path).detail(key)["donor_context"]
    assert c["status"] == "rf_supported" and c["target_evidence_origin"] == "sealed"
    (tmp_path / f"reports/{key}/donor-evidence.json").write_text("{}")
    c = MinuteBurstStore(tmp_path).detail(key)["donor_context"]
    assert c["reason"] == "invalid_evidence"


@pytest.mark.parametrize("problem", ["summary", "foreign_clock", "wrong_iq"])
def test_donor_supplement_binds_original_summary_and_each_clock(tmp_path, problem):
    key, _ = donor_window(tmp_path, 1, storage="supplement")
    donor_window(tmp_path, 2, word=0x8011)
    path = f"reports/.donor-id-v1/{key}.json"
    extra = json.loads((tmp_path / path).read_bytes())
    if problem == "summary":
        extra["summary_sha256"] = "a" * 64
    else:
        evidence = extra["evidence"]["clocks"][0]["evidence"]
        evidence["burst" if problem == "foreign_clock" else "iq_sha256"] = (
            ID[:-1] + "3" if problem == "foreign_clock" else ["f" * 64]
        )
        encoded = json.dumps(extra["evidence"], sort_keys=True, separators=(",", ":")).encode()
        extra["evidence_sha256"] = hashlib.sha256(encoded).hexdigest()
    save(tmp_path, path, extra)
    context = MinuteBurstStore(tmp_path).detail(key)["donor_context"]
    assert context["status"] == "unavailable" and context["guided_id"] is None
    assert context["reason"] == (
        "invalid_supplement" if problem == "summary" else "clock_source_mismatch"
    )


def save(root: Path, name: str, document):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(document).encode() if not isinstance(document, bytes) else document)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def client(root):
    return TestClient(
        create_app(
            build_fixture_repository(root), artifact_root=root, minute_bursts=MinuteBurstStore(root)
        )
    )


def publish_state(root, key, status, **fields):
    save(
        root,
        f"states/{key}.json",
        {
            "id": key,
            "status": status,
            "attempts": 1,
            "scheduled_utc_ns": 500,
            **fields,
        },
    )


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_profile_history_detail_and_sealed_full_and_half_artifacts(tmp_path, version):
    root = tmp_path
    hz = 1_578_046_873
    manifest = "b" * 64
    unit = 1_500_000
    iq = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(16)]
    witness_file = "frame-0016.ci16"
    witness_hash = save(root, f"recordings/{ID}/{witness_file}", b"witness")
    receipt = dict(
        schema="spf.fixed-burst-profile-verification/v1",
        verified=True,
        actual_if_hz=hz,
        requested_if_hz=1_578_046_875,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=56_000_000,
        gain_mode="slow_attack",
        samples_per_rx=16 * unit,
        iq_bytes=16 * unit * 4,
        iq_sha256=iq,
        frames=16,
        first_sample_sequence=100,
        end_sample_sequence=100 + 16 * unit,
        configuration={"samples_per_frame": unit},
        witness=dict(first_sample_sequence=100 + 16 * unit, iq_sha256=witness_hash),
        source_capture_sha256=manifest,
    )
    source = dict(
        sample_rate_hz=60_000_000,
        center_hz=hz,
        requested_if_hz=receipt["requested_if_hz"],
        channel=3,
        tuning="id",
        capture_first_sample_sequence=100,
        capture_end_sample_sequence=100 + 16 * unit,
        manifest_sha256=manifest,
        verified_sha256=save(root, f"recordings/{ID}/verified.json", receipt),
    )
    publish_state(root, ID, "verified", capture_manifest_sha256=manifest)
    views = {}
    seal = {}
    for name, lo, hi in (("full", 0, 16), ("first_half", 0, 8), ("second_half", 8, 16)):
        source_view = dict(
            source,
            view=name,
            first_sample_sequence=100 + lo * unit,
            end_sample_sequence=100 + hi * unit,
            iq_sha256=iq[lo:hi],
        )
        clocks = (
            [
                dict(
                    clock=1,
                    accepted_frames=25,
                    motion=dict(eligible_frames=22, axes={}),
                    z=dict(constant_sign_candidates=1),
                    direct=dict(same_frame_complete_xyz_slots=[]),
                    identity=dict(
                        id_word=1234, id_bits=16, id_mask="0xffff", id_ones="0x04d2", conflict=False
                    ),
                )
            ]
            if name == "second_half"
            else []
        )
        views[name] = dict(
            source=source_view,
            clocks=clocks,
            accepted_frames=25 * len(clocks),
            opportunities=150 * len(clocks),
            confirmed_ids=[1234] if clocks else [],
            status="measured" if clocks else "no_clock",
            algorithm_name="FULLSAMP03" if version == "v2" and name == "full" else "FULLSAMP02",
            seed_count=20 * len(clocks),
            wrong_spacing_seed_count=0,
            acquisition={
                "target": {"coarse_peaks": 20 * len(clocks), "best_coarse": {"sum": 0.75}}
            },
            signal_quality=dict(power_dbfs=-17, preamble_sinr_proxy_db=None),
        )
        alias = f"{name}/fullsamp-bits.png"
        seal[alias] = save(root, f"reports/{ID}/{alias}", name.encode())
        if clocks:
            z_path = "second_half/clock-01-z.json"
            z_ledger = dict(
                matched_clean_frames=2,
                frames=[{"in_band_mask": f"{mask:016x}"} for mask in (0x3FF, 0x7FF)],
                constant_sign_candidates={"zero_indices": [4], "one_indices": []},
            )
            seal[z_path] = save(root, f"reports/{ID}/{z_path}", z_ledger)
    doc = dict(
        schema=f"leo.rooftop-profile-comparison/{version}",
        source=source,
        views=views,
        status="no_clock",
        accepted_frames=0,
    )
    if version == "v2":
        comparison = dict(
            schema="leo.rooftop-fullsamp-comparison/v1",
            view="full",
            status="no_clock",
            baseline="FULLSAMP02",
            candidate="FULLSAMP03",
            clocks=[],
            bits_png="fullsamp-comparison.png",
            frames_png="fullsamp-frame-decisions.png",
            ledger="fullsamp-comparison.json",
        )
        doc["algorithm_comparison"] = comparison
        for asset in (comparison["bits_png"], comparison["frames_png"], comparison["ledger"]):
            seal[asset] = save(
                root,
                f"reports/{ID}/{asset}",
                comparison if asset.endswith("json") else asset.encode(),
            )
    seal["summary.json"] = save(root, f"reports/{ID}/summary.json", doc)
    save(root, f"reports/{ID}/sha256.json", seal)
    with client(root) as http:
        url = "/api/v1/minute-bursts"
        history = http.get(url).json()["items"][0]
        assert (history["status"], history["channel"], history["accepted_frames"]) == (
            "measured",
            3,
            0,
        )
        assert history["confirmed_ids"] == []
        assert history["profile"]["views"]["second_half"]["confirmed_ids"] == [1234]
        item = http.get(f"{url}/{ID}").json()
        assert item["report"]["schema"] == doc["schema"]
        if version == "v2":
            assert item["profile"]["algorithm_comparison"] == comparison
            assert item["profile"]["views"]["first_half"]["algorithm_name"] == "FULLSAMP02"
            assert item["profile"]["views"]["full"]["algorithm_name"] == "FULLSAMP03"
            for asset in (comparison["bits_png"], comparison["frames_png"]):
                assert http.get(f"{url}/{ID}/artifacts/{asset}").content == asset.encode()
            del seal[comparison["bits_png"]]
            save(root, f"reports/{ID}/sha256.json", seal)
            assert http.get(f"{url}/{ID}").status_code == 503
            seal[comparison["bits_png"]] = save(
                root, f"reports/{ID}/{comparison['bits_png']}", comparison["bits_png"].encode()
            )
            save(root, f"reports/{ID}/sha256.json", seal)
        else:
            assert "algorithm_comparison" not in item["profile"]
        assert "z_bit_masks" not in history
        assert item["z_bit_masks"] == {
            "full": {},
            "first_half": {},
            "second_half": {"1": {"supported": "0000000000000010", "in_band": "00000000000007ff"}},
        }
        save(root, f"reports/{ID}/{z_path}", b"corrupt")
        assert http.get(f"{url}/{ID}").status_code == 503
        save(root, f"reports/{ID}/{z_path}", z_ledger)
        assert len(item["recording"]["science_files"]) == 16
        assert item["recording"]["witness_file"] == witness_file
        assert witness_file not in item["recording"]["science_files"]
        witness_url = f"{url}/{ID}/raw/{witness_file}"
        assert http.get(witness_url).content == b"witness"
        assert http.get(f"{url}/{ID}/raw/frame-0017.ci16").status_code == 404
        save(root, f"recordings/{ID}/{witness_file}", b"wrong witness")
        assert http.get(witness_url).status_code == 503
        assert {a["name"] for a in item["report"]["artifacts"]} >= {
            "full--fullsamp-bits.png",
            "first_half--fullsamp-bits.png",
            "second_half--fullsamp-bits.png",
        }
        target = f"{url}/{ID}/artifacts/second_half--fullsamp-bits.png"
        assert http.get(target).content == b"second_half"
        assert http.get(f"{url}/{ID}/artifacts/other--fullsamp-bits.png").status_code == 404
        save(root, f"reports/{ID}/second_half/fullsamp-bits.png", b"corrupt")
        assert http.get(target).status_code == 503
        for meta in [doc["source"], *(view["source"] for view in views.values())]:
            meta["channel"] = 2
        seal["summary.json"] = save(root, f"reports/{ID}/summary.json", doc)
        save(root, f"reports/{ID}/sha256.json", seal)
        assert http.get(f"{url}/{ID}").status_code == 503
        for meta in [doc["source"], *(view["source"] for view in views.values())]:
            meta["channel"] = 3
        doc["views"]["second_half"]["source"]["iq_sha256"] = iq[:8]
        seal["summary.json"] = save(root, f"reports/{ID}/summary.json", doc)
        save(root, f"reports/{ID}/sha256.json", seal)
        assert http.get(f"{url}/{ID}").status_code == 503


def test_promoted_clock_uses_its_sealed_expanded_z_signs():
    from leo.storage.minute_profiles import z_bit_masks

    expanded = "clock-01-fullsamp04-z.json"
    raw = json.dumps(
        dict(
            constant_sign_candidates=dict(zero_indices=[0], one_indices=[63]),
            matched_clean_frames=1,
            frames=[dict(in_band_mask="ffffffffffffffff")],
        )
    ).encode()
    item = {
        "profile": {"views": {"full": {"clocks": [dict(clock=1, z_signs=2, z_artifact=expanded)]}}},
        "report": {
            "artifacts": [dict(name="full--" + expanded, sha256=hashlib.sha256(raw).hexdigest())]
        },
    }

    def read(view, name):
        assert (view, name) == ("full", expanded)
        return raw

    assert z_bit_masks(item, read)["full"][1]["supported"] == "8000000000000001"


def test_second_xyz_projected_with_one_science_view_and_excluded_witness(tmp_path):
    base = f"recordings/{ID}"
    rpt = f"reports/{ID}"
    iq = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(40)]
    manifest = "b" * 64
    first, end = 100, 60_000_100
    witness = save(tmp_path, f"{base}/frame-0040.ci16", b"witness")
    receipt = dict(
        schema="spf.fixed-direct-async-verification/v1",
        verified=True,
        actual_if_hz=1_342_343_748,
        requested_if_hz=1_342_343_750,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=56_000_000,
        gain_mode="manual",
        hardware_gain_db=30,
        samples_per_rx=60_000_000,
        iq_bytes=240_000_000,
        iq_sha256=iq,
        frames=40,
        first_sample_sequence=first,
        end_sample_sequence=end,
        witness=dict(first_sample_sequence=end, iq_sha256=witness),
        configuration=dict(samples_per_frame=1_500_000),
        source_capture_sha256=manifest,
    )
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256=manifest)
    source = dict(
        channel=2,
        tuning="xyz",
        capture_first_sample_sequence=first,
        capture_end_sample_sequence=end,
        manifest_sha256=manifest,
        verified_sha256=save(tmp_path, f"{base}/verified.json", receipt),
        center_hz=receipt["actual_if_hz"],
        requested_if_hz=receipt["requested_if_hz"],
        sample_rate_hz=receipt["sample_rate_hz"],
    )
    full = dict(
        source=dict(
            source, view="full", first_sample_sequence=first, end_sample_sequence=end, iq_sha256=iq
        ),
        clocks=[],
        status="no_clock",
        algorithm_name="FULLSAMP03",
        opportunities=0,
        confirmed_ids=[],
        accepted_frames=0,
        seed_count=0,
        wrong_spacing_seed_count=0,
        acquisition=dict(target=dict(coarse_peaks=0, best_coarse=None)),
    )
    comparison = dict(
        schema="leo.rooftop-fullsamp-comparison/v1",
        view="full",
        baseline="FULLSAMP02",
        candidate="FULLSAMP03",
        clocks=[],
        bits_png="fullsamp-comparison.png",
        frames_png="fullsamp-frame-decisions.png",
        ledger="fullsamp-comparison.json",
    )
    doc = dict(
        schema="leo.rooftop-second-fullsamp/v1",
        source=source,
        views={"full": full},
        status="no_clock",
        accepted_frames=0,
        algorithm_comparison=comparison,
    )
    with client(tmp_path) as http:
        url = f"/api/v1/minute-bursts/{ID}"
        pending = http.get(url).json()
        assert (pending["channel"], pending["manual_gain_db"], pending["status"]) == (
            2,
            30,
            "pending_analysis",
        )
        assert len(pending["recording"]["science_files"]) == 40
        assert pending["recording"]["witness_file"] == "frame-0040.ci16"
        assert http.get(f"{url}/raw/frame-0040.ci16").content == b"witness"
        seal = {
            name: save(tmp_path, f"{rpt}/{name}", name.encode())
            for name in (
                comparison["bits_png"],
                comparison["frames_png"],
                comparison["ledger"],
                "full/fullsamp-bits.png",
            )
        }
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        item = http.get(url).json()
        assert list(item["profile"]["views"]) == ["full"]
        assert item["profile"]["views"]["full"]["duration_ms"] == 1000
        assert item["profile"]["algorithm_comparison"] == comparison
        assert item["z_bit_masks"] == {"full": {}}
        assert (
            http.get(f"{url}/artifacts/full--fullsamp-bits.png").content
            == b"full/fullsamp-bits.png"
        )
        assert http.get(f"{url}/artifacts/first_half--fullsamp-bits.png").status_code == 404
        diagnostic_plots = {
            "full/carrier-doppler.png": (
                "Received carrier offset and apparent Doppler from frame timing"
            ),
            "full/frame-stretch.png": "Frame timing drift and stretch",
            "buffer-timeline.png": "Science buffers and endpoint witness",
            "full/signal-visibility.png": "Signal visibility across the one-second recording",
            "full/models-and-orbit.png": "Velocity and frequency drift by model order",
            "full/curvature-vs-fleet.png": (
                "Frame timing curvature and the visible causal TLE fleet"
            ),
        }
        for path in diagnostic_plots:
            # A file on disk becomes visible only after the report's publication seal lists it.
            seal[path] = save(tmp_path, f"{rpt}/{path}", path.encode())
            alias = path.replace("/", "--")
            assert http.get(f"{url}/artifacts/{alias}").status_code == 404
        ledger = "full/velocity-diagnostics.json"
        seal[ledger] = save(tmp_path, f"{rpt}/{ledger}", {"clocks": []})
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assets = {a["name"]: a for a in http.get(url).json()["report"]["artifacts"]}
        for path, label in diagnostic_plots.items():
            alias = path.replace("/", "--")
            assert assets[alias]["label"] == label
            response = http.get(f"{url}/artifacts/{alias}")
            assert response.headers["content-type"] == "image/png"
            assert response.content == path.encode()
        ledger_entry = assets["full--velocity-diagnostics.json"]
        assert ledger_entry["label"] == "Per-clock visibility, model fits and orbital comparison"
        assert http.get(f"{url}/artifacts/{ledger_entry['name']}").json() == {"clocks": []}
        full["algorithm_name"] = "FULLSAMP04"
        comparison.update(candidate="FULLSAMP04", baseline="FULLSAMP03")
        doc["schema"] = "leo.rooftop-second-fullsamp/v2"
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).status_code == 503
        new_paths = (
            "full/fullsamp04-timing.png",
            "full/fullsamp04-confidence.png",
            "full/fullsamp04-direct.png",
            "full/fullsamp04.json",
        )
        for path in new_paths:
            seal[path] = save(tmp_path, f"{rpt}/{path}", path.encode())
        save(tmp_path, f"{rpt}/sha256.json", seal)
        for center, bandwidth, tuning in (
            (1_342_343_750, 56_000_000, "xyz"),
            (1_341_810_378, 56_000_000, "xyz_direct"),
            (1_341_810_378, 49_680_000, "xyz_direct_49_68"),
        ):
            receipt.update(
                requested_if_hz=center, actual_if_hz=center - 2, rf_bandwidth_hz=bandwidth
            )
            receipt_hash = save(tmp_path, f"{base}/verified.json", receipt)
            for meta in (source, full["source"]):
                meta.update(
                    requested_if_hz=center,
                    center_hz=center - 2,
                    tuning=tuning,
                    verified_sha256=receipt_hash,
                )
                if tuning == "xyz_direct_49_68":
                    meta["rf_bandwidth_hz"] = bandwidth
            seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
            save(tmp_path, f"{rpt}/sha256.json", seal)
            detail = http.get(url)
            assert detail.status_code == 200, detail.text
            assert detail.json()["tuning"] == tuning
            assert detail.json()["recording"]["rf_bandwidth_hz"] == bandwidth
            assert detail.json()["rf_bandwidth_hz"] == bandwidth
            assert detail.json()["profile"]["algorithm_name"] == "FULLSAMP04"
            for path in new_paths:
                assert (
                    http.get(url + "/artifacts/" + path.replace("/", "--")).content == path.encode()
                )
            metadata = {a["name"]: a["label"] for a in detail.json()["report"]["artifacts"]}
            assert "FULLSAMP03 vs FULLSAMP04" in metadata["fullsamp-comparison.png"]
        doc["schema"] = "leo.rooftop-second-fullsamp/v3"
        full["algorithm_name"] = "FULLSAMP05"
        comparison.update(candidate="FULLSAMP05", baseline="FULLSAMP04")
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        fs05_assets = {
            "full/fullsamp05-fusion.png": "Upper XYZ sign estimates from window fusion",
            "full/fullsamp05-motion.png": "Motion-derived XYZ signs",
            "full/fullsamp05-windows.png": "Window length and overlap diagnostics",
            "full/fullsamp05-peers.png": "Overlapping clocks and interference",
            "full/fullsamp05-layout.png": "Record layout and guarded passband",
            "full/fullsamp05-assignment.png": "Frame-start assignment",
            "full/fullsamp05.json": "FULLSAMP05 upper-sign evidence",
            "full/fullsamp05-diagnostics.json": "FULLSAMP05 diagnostic measurements",
        }
        for path in fs05_assets:
            seal[path] = save(tmp_path, f"{rpt}/{path}", path.encode())
        for path in fs05_assets:
            save(tmp_path, f"{rpt}/sha256.json", {k: v for k, v in seal.items() if k != path})
            assert http.get(url).status_code == 503
        save(tmp_path, f"{rpt}/sha256.json", seal)
        detail = http.get(url).json()
        assert detail["profile"]["algorithm_name"] == "FULLSAMP05"
        # The v4 full-window primary reuses its earlier decoder comparison and clock diagnostics.
        trajectory = dict(
            algorithm_name="FULLSAMP06",
            profile="original-first",
            artifact="full/fullsamp06.json",
            evidence="full/fullsamp06-fallback.json",
            figure="full/fullsamp06-fallback.png",
        )
        v4 = dict(
            doc,
            schema="leo.rooftop-second-fullsamp/v4",
            trajectory_analysis=trajectory,
            views={
                "full": dict(
                    full,
                    algorithm_name="FULLSAMP06",
                    legacy_clock_metrics_algorithm="FULLSAMP05",
                    trajectory_analysis=trajectory,
                )
            },
        )
        v4_seal = dict(seal)
        v4_seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", v4)
        for key in ("artifact", "evidence", "figure"):
            path = trajectory[key]
            v4_seal[path] = save(tmp_path, f"{rpt}/{path}", path.encode())
        save(tmp_path, f"{rpt}/sha256.json", v4_seal)
        published = http.get(url).json()
        assert published["profile"]["algorithm_name"] == "FULLSAMP06"
        assert published["profile"]["algorithm_comparison"]["candidate"] == "FULLSAMP05"
        assert published["fullsamp"]["algorithm_name"] == "FULLSAMP05"
        assert published["profile"]["trajectory_analysis"] == trajectory
        for key in ("artifact", "evidence", "figure"):
            assert (
                http.get(url + "/artifacts/" + trajectory[key].replace("/", "--")).content
                == trajectory[key].encode()
            )
            save(
                tmp_path,
                f"{rpt}/sha256.json",
                {k: v for k, v in v4_seal.items() if k != trajectory[key]},
            )
            assert http.get(url).status_code == 503
            save(tmp_path, f"{rpt}/sha256.json", v4_seal)
        v5_trajectory = dict(
            algorithm_name="FULLSAMP07",
            profile="protected",
            native_frames=0,
            predicted_frames=0,
            qualified_target_signs=0,
            source_frames=dict.fromkeys(
                ("XY", "XZ", "YZ", "alt_XY", "alt_XZ", "alt_YZ", "prefix", "unavailable"), 0
            ),
            artifact="full/fullsamp07.json",
            figure="full/fullsamp07-selection.png",
        )
        v5 = dict(
            doc,
            schema="leo.rooftop-second-fullsamp/v5",
            trajectory_analysis=v5_trajectory,
            views={
                "full": dict(
                    full,
                    algorithm_name="FULLSAMP07",
                    legacy_clock_metrics_algorithm="FULLSAMP05",
                    trajectory_analysis=v5_trajectory,
                )
            },
        )
        v5_seal = dict(seal)
        v5_seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", v5)
        for key in ("artifact", "figure"):
            path = v5_trajectory[key]
            v5_seal[path] = save(tmp_path, f"{rpt}/{path}", path.encode())
        save(tmp_path, f"{rpt}/sha256.json", v5_seal)
        published = http.get(url).json()
        assert published["profile"]["algorithm_name"] == "FULLSAMP07"
        assert published["profile"]["trajectory_analysis"] == v5_trajectory
        assert published["fullsamp"]["algorithm_name"] == "FULLSAMP05"
        for key in ("artifact", "figure"):
            path = v5_trajectory[key]
            assert http.get(url + "/artifacts/" + path.replace("/", "--")).content == path.encode()
            save(tmp_path, f"{rpt}/sha256.json", {k: v for k, v in v5_seal.items() if k != path})
            assert http.get(url).status_code == 503
            save(tmp_path, f"{rpt}/sha256.json", v5_seal)
        assert save(tmp_path, f"{rpt}/summary.json", doc) == seal["summary.json"]
        save(tmp_path, f"{rpt}/sha256.json", seal)
        manifest = dict(
            schema="leo.rooftop-ground-tracks/v1",
            recording=ID,
            algorithm_name="FULLSAMP05",
            status="no_clock",
            clocks=[],
        )
        alias = "full--ground-tracks.json"
        supplement = f"reports/.ground-tracks-v1/{ID}"
        target = "full/ground-tracks.json"
        digest = save(tmp_path, f"{supplement}/{target}", manifest)
        bundle = dict(
            schema="leo.rooftop-ground-track-supplement/v1",
            recording=ID,
            summary_sha256=seal["summary.json"],
            parent_seal_sha256=parent_seal_hash(seal),
            artifacts={target: digest},
        )
        save(tmp_path, f"{supplement}/bundle.json", bundle)
        assert http.get(url).json()["ground_tracks"] == dict(status="no_clock", clocks=[])
        assert http.get(f"{url}/artifacts/{alias}").json() == manifest
        changed = dict(seal)
        changed["full/velocity-diagnostics.json"] = "e" * 64
        save(tmp_path, f"{rpt}/sha256.json", changed)
        assert http.get(url).json()["ground_tracks"]["status"] == "unavailable"
        assert http.get(f"{url}/artifacts/{alias}").status_code == 404
        save(tmp_path, f"{rpt}/sha256.json", seal)
        save(tmp_path, f"{supplement}/bundle.json", dict(bundle, summary_sha256="0" * 64))
        assert http.get(url).json()["ground_tracks"]["status"] == "unavailable"
        assert http.get(f"{url}/artifacts/{alias}").status_code == 404
        seal[target] = save(tmp_path, f"{rpt}/{target}", manifest)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(f"{url}/artifacts/{alias}").json() == manifest
        assert http.get(url).json()["ground_tracks"]["status"] == "no_clock"
        # A corrupt native map cannot mask the parent scan or unrelated downloads.
        save(tmp_path, f"{rpt}/{target}", dict(manifest, recording="different"))
        damaged = http.get(url).json()
        assert damaged["ground_tracks"]["status"] == "unavailable"
        assert http.get(f"{url}/artifacts/{alias}").status_code == 404
        assert http.get(f"{url}/artifacts/full--fullsamp05-fusion.png").status_code == 200
        # The following legacy-clock checks continue with an original report with no map files.
        del seal[target]
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert detail["xyz_byte_offsets"]["accepted_clock_frames"] == 0
        assert detail["xyz_byte_offsets"]["nominal_axis_start_bytes"] == {"X": 31, "Y": 39, "Z": 47}
        # Old profiles have no LOS metrics. New native and repaired bundles use the same URLs.
        download = "/api/v1/minute-bursts/los-trends.csv"
        q = [("burst", ID), ("burst", ID)]
        assert "los_metrics" not in http.get(url).json()
        assert list(csv.reader(io.StringIO(http.get(download, params=q).text))) == [
            list(los.CSV_FIELDS)
        ]
        los_doc = dict(
            schema="leo.rooftop-los-metrics/v1",
            algorithm_name="FULLSAMP05",
            recording=ID,
            source_capture_sha256="b" * 64,
            status="no_clock",
            clocks=[],
        )

        def add_products(directory, tag):
            buf = io.StringIO(newline="")
            w = csv.DictWriter(buf, los.CSV_FIELDS)
            w.writeheader()
            w.writerow(
                dict(
                    recording=ID,
                    scan_status="no_clock",
                    history_status=tag,
                    algorithm_name="FULLSAMP05",
                    source_capture_sha256=los_doc["source_capture_sha256"],
                )
            )
            files = {los.MANIFEST: los_doc, los.CSV: buf.getvalue().encode()}
            return {
                p: save(tmp_path, f"{directory}/{p}", files.get(p, tag.encode()))
                for p in los.ASSETS
            }

        seal.update(add_products(rpt, "native"))
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).json()["los_metrics"] == {"status": "no_clock", "clocks": []}
        for path in los.ASSETS[2:]:
            assert http.get(f"{url}/artifacts/{path.replace('/', '--')}").content == b"native"
        los_supplement = f"reports/{los.DIRECTORY}/{ID}"
        los_doc["history"] = {"status": "partial"}
        bundle_parts = add_products(los_supplement, "repaired")
        los_bundle = dict(
            schema="leo.rooftop-los-supplement/v1",
            recording=ID,
            assets=bundle_parts,
            summary_sha256=seal["summary.json"],
            parent_seal_sha256=canonical_digest(seal).removeprefix("sha256:"),
        )
        save(tmp_path, f"{los_supplement}/bundle.json", los_bundle)
        assert http.get(url).json()["los_metrics"]["history_status"] == "partial"
        assert http.get(f"{url}/artifacts/full--los-carrier.png").content == b"repaired"
        exported = http.get(download, params=q)
        assert exported.status_code == 200 and exported.headers["content-type"].startswith(
            "text/csv"
        )
        combined = list(csv.DictReader(io.StringIO(exported.text)))
        assert len(combined) == 1 and combined[0]["history_status"] == "repaired"
        save(tmp_path, f"{los_supplement}/{los.CSV}", b"corrupt")
        assert http.get(download, params=q).status_code == 503
        save(
            tmp_path, f"{los_supplement}/bundle.json", dict(los_bundle, parent_seal_sha256="0" * 64)
        )
        assert http.get(url).json()["los_metrics"]["status"] == "unavailable"
        assert http.get(f"{url}/artifacts/full--los-carrier.png").status_code == 404
        assert http.get(download, params=q).status_code == 503
        assert http.get(download, params=[("burst", ID)] * 101).status_code == 422
        assert http.get(download, params={"burst": "../dir"}).status_code == 422
        for path in los.ASSETS:
            del seal[path]
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert "held_marker_candidates" not in detail["xyz_byte_offsets"]
        assert "xyz_decision_audit" not in detail
        metadata = {a["name"]: a["label"] for a in detail["report"]["artifacts"]}
        assert "FULLSAMP04 vs FULLSAMP05" in metadata["fullsamp-comparison.png"]
        for path, label in fs05_assets.items():
            alias = path.replace("/", "--")
            assert metadata[alias] == label
            assert http.get(f"{url}/artifacts/{alias}").content == path.encode()
        counts = dict(baseline=0, added=0, shadow_added=0, conflicts=0, shadow_conflicts=0)
        audit = dict(
            schema="leo.rooftop-xyz-decision-audit/v1",
            recording=ID,
            algorithm_name="FULLSAMP05",
            nominal_directory_bytes=24,
            clocks=[],
            summary=dict(
                status="no_clock",
                clocks=0,
                opportunities=0,
                accepted_frames=0,
                eligible_frames=0,
                supported_frames=0,
                fill_frames=0,
                axes={a: counts for a in "XYZ"},
                directories=[],
            ),
        )
        for path, blob in (
            ("full/xyz-decision-audit.json", audit),
            ("full/xyz-decision-audit.png", b"decision plot"),
        ):
            seal[path] = save(tmp_path, f"{rpt}/{path}", blob)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).json()["xyz_decision_audit"] == dict(
            status="available", summary=audit["summary"]
        )
        assert http.get(url + "/artifacts/full--xyz-decision-audit.png").content == b"decision plot"
        assert http.get(url + "/artifacts/full--xyz-decision-audit.json").json() == audit
        save(tmp_path, f"{rpt}/full/xyz-decision-audit.json", dict(audit, recording="other"))
        assert http.get(url).json()["xyz_decision_audit"] == dict(status="unavailable")
        estimates = {
            a: dict(baseline=30, promoted=30 + gain, added=gain, strict_added=gain // 2)
            for a, gain in zip("XYZ", (12, 8, 2), strict=True)
        }
        full.update(
            accepted_frames=2,
            status="measured",
            clocks=[
                dict(
                    clock=1,
                    accepted_frames=2,
                    identity=dict(
                        id_word=None, id_bits=0, id_mask="0000", id_ones="0000", conflict=False
                    ),
                    motion=dict(eligible_frames=2, axes={}),
                    motion_artifact="clock-01-fullsamp04-motion.json",
                    z=dict(artifact="clock-01-z.json", constant_sign_candidates=0),
                    direct=dict(same_frame_complete_xyz_slots=[]),
                    upper_sign_estimates=estimates,
                )
            ],
        )
        comparison["clocks"] = [{"clock": 1}]
        for filename, content in (
            ("clock-01-fullsamp04-motion.json", {}),
            ("clock-01-direct-signs.json", {}),
            (
                "clock-01-z.json",
                dict(
                    constant_sign_candidates=dict(zero_indices=[], one_indices=[]),
                    frames=[],
                    matched_clean_frames=0,
                ),
            ),
        ):
            path = f"full/{filename}"
            seal[path] = save(tmp_path, f"{rpt}/{path}", content)
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        detail = http.get(url).json()
        assert detail["xyz_byte_offsets"]["marker_supported_frames"] is None
        projected_clock = detail["profile"]["views"]["full"]["clocks"][0]
        assert projected_clock["upper_sign_estimates"] == estimates
        estimates["X"]["strict_added"] = estimates["X"]["added"] + 1
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).status_code == 503
        estimates["X"]["strict_added"] = 6
        full["source"]["rf_bandwidth_hz"] = 56_000_000
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).status_code == 503
        full["source"]["rf_bandwidth_hz"] = receipt["rf_bandwidth_hz"]
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        receipt["actual_if_hz"] = receipt["requested_if_hz"] + 5
        save(tmp_path, f"{base}/verified.json", receipt)
        assert http.get(url).status_code == 503
        receipt["actual_if_hz"] = receipt["requested_if_hz"] - 2
        save(tmp_path, f"{base}/verified.json", receipt)
        save(tmp_path, f"{rpt}/buffer-timeline.png", b"changed after publication")
        assert http.get(f"{url}/artifacts/buffer-timeline.png").status_code == 503
        full["source"]["iq_sha256"] = [*iq[1:], witness]
        seal["summary.json"] = save(tmp_path, f"{rpt}/summary.json", doc)
        save(tmp_path, f"{rpt}/sha256.json", seal)
        assert http.get(url).status_code == 503


def test_running_production_api_discovers_new_random_frame_png(tmp_path):
    for relative in ("qualification/trusted-campaigns", "recordings", "web"):
        (tmp_path / relative).mkdir(parents=True)
    settings = ProductionSettings(
        database_url="postgresql+psycopg://unused@127.0.0.1:1/unused",
        bulk_root=tmp_path,
        static_directory=tmp_path / "web",
        tle_root=tmp_path / "tle",
    )
    root = tmp_path / "rooftop-minute"
    url = "/api/v1/minute-bursts"
    png = "random-linear-fits.png"
    data = b"\x89PNG\r\n\x1a\n"
    with TestClient(create_production_app(settings)) as http:
        assert http.get(url).json()["items"] == []
        publish_state(root, ID, "verified", capture_manifest_sha256="source")
        save(
            root,
            f"recordings/{ID}/verified.json",
            dict(
                source_capture_sha256="source",
                frames=8,
                sample_rate_hz=60_000_000,
                actual_if_hz=1_328_046_872,
                rf_bandwidth_hz=56_000_000,
                samples_per_rx=12_000_000,
                iq_bytes=48_000_000,
                gain_mode="manual",
                witness={"iq_file": "frame-0008.ci16"},
            ),
        )
        digest = save(root, f"reports/{ID}/{png}", data)
        save(
            root,
            f"reports/{ID}/summary.json",
            {
                "source": {"manifest_sha256": "source"},
                "status": "no_clock",
                "artifacts": [
                    {"name": png, "kind": "png", "sha256": digest, "byte_count": len(data)}
                ],
            },
        )
        assert http.get(url).json()["items"][0]["id"] == ID
        image = http.get(f"{url}/{ID}/artifacts/{png}")
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"
        assert image.content == data


def test_keyset_history_and_expired_and_unlimited_schedule(tmp_path):
    http = client(tmp_path)
    path = "/api/v1/minute-bursts"
    assert http.get(path).json()["items"] == []
    keys = ["20261129T180000Z", ID, ID[:-1] + "2", ID[:-1] + "3"]
    for key in keys:
        publish_state(tmp_path, key, "skipped")
    save(tmp_path, "control.json", {"enabled": True, "expires_utc_ns": 1})
    page = http.get(path + "?limit=2").json()
    assert "last_analysis_pacing_check" not in page["schedule"]
    assert not page["schedule"]["active"] and page["next_before"] == keys[2]
    assert [i["id"] for i in page["items"]] == keys[::-1][:2]
    save(tmp_path, "control.json", {"enabled": True, "expires_utc_ns": None})
    pacing = dict(
        schema="leo.rooftop-analysis-pacing/v1",
        checked_utc_ns=1_000_000_000,
        status="deferred",
        reasons=["oldest_unpublished_overdue"],
        unpublished=1,
        oldest_scheduled_age_s=314,
        max_analysis_age_s=300,
        max_unpublished=6,
        pending=0,
        analyzing=0,
        retry_ready=0,
        retry_delayed=1,
    )
    save(tmp_path, "pacing.json", pacing)
    assert http.get(path).json()["schedule"]["last_analysis_pacing_check"] == pacing
    pacing.update(
        start_period_s=45, max_unpublished=10, max_running_age_s=900,
        live_running=1, unconfirmed_analyzing=0, analyzing=1, retry_delayed=0,
        oldest_waiting_age_s=None, oldest_running_age_s=901, oldest_scheduled_age_s=901,
        reasons=["oldest_running_overdue"],
    )
    save(tmp_path, "pacing.json", pacing)
    assert http.get(path).json()["schedule"]["last_analysis_pacing_check"] == pacing
    page = http.get(path + "?limit=2&before=" + keys[2]).json()
    assert [i["id"] for i in page["items"]] == [ID, keys[0]]
    assert page["schedule"]["active"] and page["next_before"] is None
    assert http.get(path + "/not-an-id").status_code == 422


def test_motion_history_preserves_clock_identity_and_only_serves_registered_outputs(tmp_path):
    root = "reports/" + ID
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    manifest = "source"
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256=manifest)
    save(
        tmp_path,
        f"recordings/{ID}/verified.json",
        dict(
            source_capture_sha256=manifest,
            actual_if_hz=1_328_046_872,
            gain_mode="manual",
            frames=8,
            sample_rate_hz=60_000_000,
            rf_bandwidth_hz=56_000_000,
            samples_per_rx=12_000_000,
            iq_bytes=48_000_000,
            witness={"iq_file": "frame-0008.ci16"},
        ),
    )
    motion = dict(
        method="random-frame-xy-motion-v1",
        status="measured",
        measured_clocks=1,
        supported_by_clock=[dict(clock=2, x=26, y=0)],
    )
    prior = {
        **motion,
        "method": "all64-velocity-prior-v1",
        "supported_by_clock": [dict(clock=2, x=30, y=4)],
    }
    assets = []
    recovery = dict(status="strict_clock", additional_clocks=0, clocks=[dict(clock=2)])
    for filename, data in [
        ("clock-02-xy-motion.png", b"PNG"),
        ("clock-02-xy-motion.json", b"{}"),
        ("clock-02-velocity-bits.png", b"bits"),
        ("clock-02-velocity-folds.png", b"folds"),
        ("clock-02-velocity-prior.json", b"{}"),
        ("clock-02-recovery-frames.csv", b"slot,tier\n0,strict\n"),
    ]:
        sha = save(tmp_path, f"{root}/{filename}", data)
        assets.append(
            dict(name=filename, kind=filename.split(".")[-1], byte_count=len(data), sha256=sha)
        )
    summary = dict(
        source={"manifest_sha256": manifest},
        status="analyzed",
        artifacts=assets,
        xy_motion=motion,
        velocity_prior=prior,
        recovery=recovery,
        clocks=[dict(clock=2, xy_motion={"status": "analyzed"})],
    )
    save(tmp_path, root + "/summary.json", summary)
    item = http.get(base).json()["items"][0]
    assert item["xy_motion"] == motion and "clocks" not in item
    assert item["velocity_prior"] == prior
    assert item["recovery"] == recovery
    assert http.get(f"{base}/{ID}/artifacts/clock-02-recovery-frames.csv").content.startswith(
        b"slot,tier"
    )
    for stem in ("bits", "folds"):
        response = http.get(f"{base}/{ID}/artifacts/clock-02-velocity-{stem}.png")
        assert response.headers["content-type"] == "image/png" and response.content == stem.encode()
    assert http.get(f"{base}/{ID}").json()["report"]["clocks"] == summary["clocks"]
    assert (
        http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.png").headers["content-type"]
        == "image/png"
    )
    assert http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.json").json() == {}
    save(tmp_path, f"{root}/clock-02-xy-motion.png", b"changed")
    assert http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.png").status_code == 503


def test_verified_recording_moves_through_analysis_then_serves_only_attested_files(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts/" + ID
    raw, reports = "recordings/" + ID, "reports/" + ID
    cap = save(tmp_path, f"{raw}/capture.json", {"frames": 1})
    iq = save(tmp_path, f"{raw}/frame-0000.ci16", b"capture")
    wit = save(tmp_path, f"{raw}/frame-0001.ci16", b"witness")
    save(
        tmp_path,
        f"{raw}/verified.json",
        dict(
            source_capture_sha256=cap,
            frames=1,
            actual_if_hz=1_328_046_872,
            sample_rate_hz=60_000_000,
            rf_bandwidth_hz=56_000_000,
            samples_per_rx=12_000_000,
            iq_bytes=48_000_000,
            gain_mode="manual",
            iq_sha256=[iq],
            witness={"iq_file": "frame-0001.ci16", "iq_sha256": wit},
        ),
    )
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256=cap, window_index=1)
    historical = http.get(base).json()
    assert historical["status"] == "pending_analysis"
    assert historical["channel"] == 2 and historical["planned_channel"] is None
    save(tmp_path, f"work/{ID}.json", {"status": "analysis_failed", "error": "incomplete buffer"})
    assert http.get(base).json()["message"] == "incomplete buffer"
    data = b"\x89PNG\r\n\x1a\n"
    sha = save(tmp_path, f"{reports}/overview.png", data)
    report = dict(
        status="no_clock",
        source={"manifest_sha256": cap},
        reason="No frame clock",
        clocks=[],
        clock_count=0,
        accepted_frames=0,
        stable_x_bits=0,
        artifacts=[
            {
                "name": "overview.png",
                "label": "Frame search",
                "kind": "png",
                "sha256": sha,
                "byte_count": len(data),
            }
        ],
    )
    save(tmp_path, f"{reports}/summary.json", report)
    assert http.get(base).json()["status"] == "no_clock"
    assert http.get(base).json()["recording"]["science_files"] == ["frame-0000.ci16"]
    assert http.get(base + "/artifacts/overview.png").content == data
    assert http.get(base + "/raw/frame-0000.ci16").content == b"capture"
    assert http.get(base + "/raw/frame-0001.ci16").content == b"witness"
    assert http.get(base + "/raw/frame-0009.ci16").status_code == 404
    assert http.get(base + "/artifacts/secret.json").status_code == 404
    save(tmp_path, f"{raw}/frame-0000.ci16", b"changed")
    assert http.get(base + "/raw/frame-0000.ci16").status_code == 503
    (tmp_path / reports / "overview.png").unlink()
    (tmp_path / reports / "overview.png").symlink_to(tmp_path / raw / "frame-0000.ci16")
    assert http.get(base + "/artifacts/overview.png").status_code == 503
    save(
        tmp_path, f"{reports}/summary.json", {**report, "source": {"manifest_sha256": "different"}}
    )
    assert http.get(base).status_code == 503


def test_channel_history_identifies_measured_tuning_independently_of_plan(tmp_path):
    http = client(tmp_path)
    root = "/api/v1/minute-bursts"
    targets = [
        (1, 1_078_046_875),
        (2, 1_328_046_875),
        (3, 1_578_046_875),
        (4, 1_828_046_875),
        (None, 1_090_000_000),
        (None, None),
    ]
    windows = []
    for index, (_, target) in enumerate(targets):
        key = f"20261129T180{index}00Z-01"
        windows.append(key)
        publish_state(
            tmp_path,
            key,
            "verified",
            capture_manifest_sha256=key,
            plan_id="example",
            plan_ordinal=index,
            planned_channel=4,
            planned_if_hz=1_828_046_875,
        )
        receipt = {"source_capture_sha256": key, "gain_mode": "manual"}
        if target is not None:
            receipt["actual_if_hz"] = target - 3
        save(tmp_path, f"recordings/{key}/verified.json", receipt)
    publish_state(tmp_path, ID, "skipped", planned_channel=3, planned_if_hz=1_578_046_875)
    rows = {r["id"]: r for r in http.get(root).json()["items"]}
    for index, (key, (channel, target)) in enumerate(zip(windows, targets, strict=True)):
        assert rows[key]["channel"] == channel
        assert rows[key]["actual_if_hz"] == (target - 3 if target else None)
        assert rows[key]["planned_channel"] == 4
        assert (rows[key]["plan_id"], rows[key]["plan_ordinal"]) == ("example", index)
    assert rows[ID]["channel"] is None and rows[ID]["actual_if_hz"] is None
    assert (rows[ID]["planned_channel"], rows[ID]["planned_if_hz"]) == (3, 1_578_046_875)
    assert rows[ID]["plan_id"] is None and rows[ID]["plan_ordinal"] is None


def test_quality_history_and_bound_supplement(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256="source")
    report = dict(source={"manifest_sha256": "source"}, status="no_clock", artifacts=[])
    sha = save(tmp_path, f"reports/{ID}/summary.json", report)
    q = dict(
        schema="leo.rooftop-minute-quality/v1",
        manifest_sha256="source",
        diagnosis="No pairs",
        rf_dbfs=-15.3,
        preamble_sinr_db=None,
        seed_pairs=0,
        stages=[],
    )
    supplement = f"reports/.quality-v1/{ID}.json"
    save(tmp_path, supplement, {"summary_sha256": sha, "quality": q})
    summary = http.get(base).json()["items"][0]["quality"]
    assert summary["rf_dbfs"] == -15.3 and summary["preamble_sinr_db"] is None
    assert "stages" not in summary
    save(tmp_path, supplement, {"summary_sha256": "changed", "quality": q})
    assert http.get(base).status_code == 503
    payload = json.dumps(q).encode()
    digest = save(tmp_path, f"reports/{ID}/quality.json", payload)
    report["artifacts"] = [dict(name="quality.json", sha256=digest, byte_count=len(payload))]
    save(tmp_path, f"reports/{ID}/summary.json", report)
    assert http.get(base).json()["items"][0]["quality"] == summary
    save(tmp_path, f"reports/{ID}/quality.json", b"{}")
    assert http.get(base).status_code == 503


def test_gain_comes_from_bound_receipt_and_plan_survives_failed_attempts(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    manual, slow, failed = (ID[:-1] + str(i) for i in (1, 2, 3))
    for key, mode in [(manual, "manual"), (slow, "slow_attack")]:
        fields = {} if mode == "manual" else {"planned_gain_mode": mode}
        publish_state(tmp_path, key, "verified", capture_manifest_sha256=key, **fields)
        save(
            tmp_path,
            f"recordings/{key}/verified.json",
            {
                "source_capture_sha256": key,
                "gain_mode": mode,
                **({"manual_gain_db": 30} if mode == "manual" else {}),
            },
        )
    publish_state(tmp_path, failed, "failed", planned_gain_mode="slow_attack")
    rows = {r["id"]: r for r in http.get(base).json()["items"]}
    assert rows[manual]["gain_mode"] == "manual" and rows[manual]["manual_gain_db"] == 30
    assert rows[manual]["planned_gain_mode"] is None
    assert rows[slow]["gain_mode"] == "slow_attack" and rows[slow]["manual_gain_db"] is None
    assert rows[failed]["gain_mode"] is None and rows[failed]["planned_gain_mode"] == "slow_attack"
    save(tmp_path, f"recordings/{slow}/verified.json", {"source_capture_sha256": "other"})
    assert http.get(base).status_code == 503
