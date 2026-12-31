import pytest

from audit_pins import audit_pins


def test_cpu_build_audits_base_release_and_preserves_all_other_pins():
    assert audit_pins([
        {"name": "torch", "version": "2.16.0+cpu"},
        {"name": "Setuptools", "version": "84.1.0"},
        {"name": "my_package", "version": "1.2.3"},
    ]) == ["my-package==1.2.3", "setuptools==84.1.0", "torch==2.16.0"]


def test_arm_cpu_wheel_without_suffix_is_retained():
    assert audit_pins([{"name": "torch", "version": "2.16.0"}]) == ["torch==2.16.0"]


@pytest.mark.parametrize("packages", [
    [],
    [{"name": "torch", "version": "2.16.0+cu128"}],
    [{"name": "torch", "version": "2.16.0"}, {"name": "Torch", "version": "2.16.0"}],
])
def test_incomplete_or_unexpected_dependency_inventory_fails_closed(packages):
    with pytest.raises(ValueError):
        audit_pins(packages)
