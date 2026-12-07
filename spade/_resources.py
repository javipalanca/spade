"""Prepare the current process for many simultaneous XMPP connections."""

import logging

logger = logging.getLogger(__name__)


def ensure_file_descriptor_limit(target: int | None) -> int | None:
    """Raise the process soft file descriptor limit when the platform permits it.

    Keep an existing higher limit and never change the hard limit. A rejected
    increase is logged and the effective soft limit is returned. Platforms
    without RLIMIT_NOFILE, including native Windows, are left unchanged.

    Args:
        target: Desired minimum soft limit for open file descriptors. This is
            a process limit, not a limit on simultaneous negotiations. None or zero
            disables adjustment.

    Returns:
        The effective soft limit, which may be lower than target or equal to
        resource.RLIM_INFINITY. None means the platform does not expose this
        resource limit or adjustment is disabled; it does not mean that sockets
        are unlimited.

    Raises:
        ValueError: If target is invalid.
        OSError: If querying the current resource limits fails.
    """
    if target is None:
        return None
    if isinstance(target, bool) or not isinstance(target, int) or target < 0:
        raise ValueError("fd_limit_target must be a non-negative integer or None")
    if target == 0:
        return None

    try:
        import resource
    except ImportError:  # Windows
        return None

    if not hasattr(resource, "RLIMIT_NOFILE"):
        return None
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY or soft >= target:
        return soft

    requested = target if hard == resource.RLIM_INFINITY else min(target, hard)
    if requested > soft:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (requested, hard))
        except (OSError, ValueError) as exc:
            logger.warning("Cannot raise the file descriptor limit: %s", exc)
        else:
            soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
            logger.info("File descriptor limit raised to %s", soft)

    if soft < target:
        logger.warning(
            "File descriptor limit is %s (requested %s, hard limit %s); "
            "this limits the number of simultaneous connections",
            soft,
            target,
            hard,
        )
    return soft
