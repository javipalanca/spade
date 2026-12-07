"""Configuration of automatic agent startup protection."""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class StartupOptions:
    """Set process-wide startup defaults when constructing the options.

    Explicit arguments override environment variables; omitted arguments read
    the environment once. These settings bound connection work, not the number
    of running agents.

    Attributes:
        max_concurrent_starts: Maximum simultaneous connection attempts.
            Defaults to SPADE_STARTUP_CONCURRENCY, or 100.
        fd_limit_target: Desired soft file descriptor limit. Defaults to
            SPADE_FD_LIMIT_TARGET, or 16384. None or zero disables adjustment.

    Raises:
        ValueError: If an environment variable or explicit value is invalid.
    """

    max_concurrent_starts: int = field(
        default_factory=lambda: int(os.environ.get("SPADE_STARTUP_CONCURRENCY", "100"))
    )
    fd_limit_target: int | None = field(
        default_factory=lambda: int(os.environ.get("SPADE_FD_LIMIT_TARGET", "16384"))
    )

    def __post_init__(self) -> None:
        """Reject invalid settings before starting any connections.

        Raises:
            ValueError: If concurrency is not positive or the FD target is invalid.
        """
        if (
            type(self.max_concurrent_starts) is not int
            or self.max_concurrent_starts < 1
        ):
            raise ValueError("max_concurrent_starts must be a positive integer")
        if self.fd_limit_target is not None and (
            type(self.fd_limit_target) is not int or self.fd_limit_target < 0
        ):
            raise ValueError("fd_limit_target must be a non-negative integer or None")
