import pytest

from leo.contracts.starlink_frequency import DIRECT_XYZ_IF_HZ, SECOND_XYZ_IF_HZ, second_xyz_tuning


def test_xyz_profiles_identify_the_commanded_center_and_rf_bandwidth():
    assert second_xyz_tuning(SECOND_XYZ_IF_HZ) == "xyz"
    assert second_xyz_tuning(DIRECT_XYZ_IF_HZ) == "xyz_direct"
    assert second_xyz_tuning(DIRECT_XYZ_IF_HZ, 49_680_000) == "xyz_direct_49_68"
    for center, width in ((SECOND_XYZ_IF_HZ, 49_680_000), (DIRECT_XYZ_IF_HZ, 50_000_000)):
        with pytest.raises(ValueError, match="unsupported"):
            second_xyz_tuning(center, width)
