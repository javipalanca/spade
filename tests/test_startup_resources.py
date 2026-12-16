import sys
from types import SimpleNamespace

import pytest
from spade._resources import ensure_file_descriptor_limit


@pytest.mark.parametrize(
    "soft, hard, expected",
    [
        (256, 16384, 16384),
        (256, -1, 16384),
        (256, 1024, 1024),
        (32768, 32768, 32768),
        (-1, -1, -1),
    ],
)
def test_descriptor_limits(monkeypatch, soft, hard, expected):
    """Raise the soft limit without lowering it or changing the hard limit."""
    limits = [soft, hard]

    def setrlimit(kind, pair):
        """Record the requested limits and enforce an unchanged hard limit."""
        assert pair[1] == hard
        limits[:] = pair

    monkeypatch.setitem(
        sys.modules,
        "resource",
        SimpleNamespace(
            RLIMIT_NOFILE=1,
            RLIM_INFINITY=-1,
            getrlimit=lambda kind: tuple(limits),
            setrlimit=setrlimit,
        ),
    )
    assert ensure_file_descriptor_limit(16384) == expected


def test_descriptor_refusal(monkeypatch):
    """An OS refusal leaves the effective limit available to the caller."""

    def refused(*args):
        """Simulate a system refusing to raise the soft limit."""
        raise OSError("denied")

    monkeypatch.setitem(
        sys.modules,
        "resource",
        SimpleNamespace(
            RLIMIT_NOFILE=1,
            RLIM_INFINITY=-1,
            getrlimit=lambda kind: (256, 16384),
            setrlimit=refused,
        ),
    )
    assert ensure_file_descriptor_limit(16384) == 256


def test_without_resource_module(monkeypatch):
    """Unsupported platforms skip Unix resource adjustment."""
    monkeypatch.setitem(sys.modules, "resource", None)
    assert ensure_file_descriptor_limit(16384) is None


@pytest.mark.parametrize("target", [None, 0])
def test_no_target_changes_nothing(target):
    assert ensure_file_descriptor_limit(target) is None


@pytest.mark.parametrize("target", [-1, True, 1.5, "1024"])
def test_an_invalid_target(target):
    with pytest.raises(ValueError):
        ensure_file_descriptor_limit(target)


def test_a_platform_without_a_descriptor_limit(monkeypatch):
    monkeypatch.setitem(sys.modules, "resource", SimpleNamespace())
    assert ensure_file_descriptor_limit(16384) is None
