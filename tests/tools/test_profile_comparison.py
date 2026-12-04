import json

from tools.rooftop_burst_replay import profile_comparison as comparison


def make_clock(folder, view, number, starts, *, bits=(), changing=(), signs=None, word=None):
    signs = signs or {}
    artifact = f"clock-{number:02d}-z.json"
    (folder / view).mkdir(exist_ok=True)
    (folder / view / artifact).write_text(
        json.dumps(
            {
                "constant_sign_candidates": {
                    "zero_indices": [i for i, sign in signs.items() if sign == 0],
                    "one_indices": [i for i, sign in signs.items() if sign == 1],
                },
            }
        )
    )
    return dict(
        clock=number,
        accepted_eighth_sample_counters=starts,
        identity={"id_word": word},
        motion={"axes": {"X": {"supported_indices": bits, "changing_indices": changing}}},
        z={"artifact": artifact, "constant_sign_candidates": len(signs)},
    )


def view(*clocks):
    return dict(
        algorithm_name="FULLSAMP02",
        clocks=clocks,
        confirmed_ids=sorted(
            {c["identity"]["id_word"] for c in clocks if c["identity"]["id_word"] is not None}
        ),
    )


def test_hardware_counter_registration_preserves_independent_bits_and_half_only_ids(tmp_path):
    base = 2**54
    full = make_clock(
        tmp_path,
        "full",
        1,
        [base, base + 100, base + 200],
        bits=[0, 9],
        changing=[0],
        signs={55: 1, 56: 0},
    )
    left = make_clock(tmp_path, "first_half", 3, [base + 8], bits=[0, 1], signs={55: 0})
    right = make_clock(
        tmp_path, "second_half", 5, [base + 198, base + 300], bits=[1, 3], signs={55: 1}, word=32611
    )
    result = comparison.compare_views(
        dict(full=view(full), first_half=view(left), second_half=view(right)), tmp_path
    )
    assert result["frames"] == dict(
        full=3,
        first_half=1,
        second_half=2,
        shared=2,
        ambiguous_full=0,
        ambiguous_halves=0,
        full_only=1,
        halves_only=1,
        distinct=4,
    )
    assert result["ids"]["full"] == [] and result["ids"]["half_union"] == [32611]
    (clock,) = result["clocks"]
    assert clock["linked_half_clocks"] == dict(first_half=3, second_half=5)
    assert clock["fields"]["X"]["supported"]["half_union"] == [0, 1, 3]
    assert clock["fields"]["X"]["supported"]["full_only"] == [9]
    assert clock["fields"]["Z"]["opposite_to_full"] == [55]
    assert clock["fields"]["Z"]["opposite_between_halves"] == [55]
    assert result["unmatched_half_clocks"] == []
    comparison.render(tmp_path / "comparison.png", result)
    assert (tmp_path / "comparison.png").read_bytes().startswith(b"\x89PNG")


def test_ambiguous_starts_are_never_double_counted_or_used_to_link_clocks(tmp_path):
    full = view(make_clock(tmp_path, "full", 1, [100]), make_clock(tmp_path, "full", 2, [108]))
    half = view(make_clock(tmp_path, "first_half", 2, [104]))
    result = comparison.compare_views(
        dict(full=full, first_half=half, second_half=view()), tmp_path
    )
    assert result["frames"]["shared"] == 0
    assert result["frames"]["ambiguous_full"] == 2
    assert result["frames"]["ambiguous_halves"] == 1
    assert result["frames"]["distinct"] is None
    assert all(not c["linked_half_clocks"] for c in result["clocks"])
    assert len(result["unmatched_half_clocks"]) == 1


def test_different_confirmed_ids_prevent_bit_union_and_clocks_can_exist_only_in_a_half(tmp_path):
    full = view(make_clock(tmp_path, "full", 1, [80], bits=[1], word=19))
    half = view(make_clock(tmp_path, "first_half", 1, [80], bits=[2], word=20))
    result = comparison.compare_views(
        dict(full=full, first_half=half, second_half=view()), tmp_path
    )
    assert result["clocks"][0]["id_conflict"] and result["clocks"][0]["linked_half_clocks"] == {}
    assert result["clocks"][0]["fields"]["X"]["supported"]["half_union"] == []
    half_only = comparison.compare_views(
        dict(full=view(), first_half=half, second_half=view()), tmp_path
    )
    assert half_only["frames"]["distinct"] == 1 and half_only["unmatched_half_clocks"]
    comparison.render(tmp_path / "half-only.png", half_only)
