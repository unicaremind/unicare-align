import pytest

from unicare_align import (
    BATCH_RULES_VERSIONS,
    COMPAT_PROFILES,
    FORMAT_PROFILES,
    RECOMMENDED_PROFILES,
    UNITS_PROFILES,
    is_compat_profile,
    recommended_profile_for,
)
from unicare_align.cleaning import CLEANING_PROFILES
from unicare_align.parsing import PARSING_PROFILES
from unicare_align.transforms import TRANSFORM_PROFILES


def test_recommended_profiles_are_valid_and_not_compat():
    assert RECOMMENDED_PROFILES["format"] == "iso8601-v2"
    assert RECOMMENDED_PROFILES["batch"] == "iso8601-v2"
    assert RECOMMENDED_PROFILES["units"] == "units-v2"
    assert RECOMMENDED_PROFILES["parsing"] == "fhir-r4-v2"
    assert RECOMMENDED_PROFILES["cleaning"] == "cleaning-v2"
    assert RECOMMENDED_PROFILES["transforms"] == "transform-v2"

    assert RECOMMENDED_PROFILES["format"] in FORMAT_PROFILES
    assert RECOMMENDED_PROFILES["batch"] in BATCH_RULES_VERSIONS
    assert RECOMMENDED_PROFILES["units"] in UNITS_PROFILES
    assert RECOMMENDED_PROFILES["parsing"] in PARSING_PROFILES
    assert RECOMMENDED_PROFILES["cleaning"] in CLEANING_PROFILES
    assert RECOMMENDED_PROFILES["transforms"] in TRANSFORM_PROFILES

    for domain, profile in RECOMMENDED_PROFILES.items():
        assert recommended_profile_for(domain) == profile
        assert not is_compat_profile(profile)


def test_compat_profiles_cover_all_legacy_host_profiles():
    expected = {
        "portable-v1",
        "unicareos-iso8601-v1",
        "unicareos-units-v1",
        "unicareos-standardization-v1",
        "unicareos-cleaning-v1",
        "unicareos-transform-v1",
    }
    assert set(COMPAT_PROFILES) == expected
    all_declared = (
        set(FORMAT_PROFILES)
        | set(UNITS_PROFILES)
        | set(PARSING_PROFILES)
        | set(CLEANING_PROFILES)
        | set(TRANSFORM_PROFILES)
    )
    assert expected <= all_declared
    for name, meta in COMPAT_PROFILES.items():
        assert is_compat_profile(name)
        assert meta.name == name
        assert meta.kind == "compat"
        assert meta.replacement is not None
        assert not is_compat_profile(meta.replacement)


def test_unknown_domain_raises_value_error():
    with pytest.raises(ValueError, match="no recommended profile"):
        recommended_profile_for("unknown")
