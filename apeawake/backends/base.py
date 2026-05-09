from abc import ABC, abstractmethod


class SleepBackend(ABC):
    """
    Abstract base for OS-specific sleep prevention.
    Each backend must implement acquire() and release().
    acquire() should be non-blocking — the lock is held
    in a background thread/process, not by blocking the caller.
    """

    @abstractmethod
    def acquire(self) -> None:
        """Start preventing sleep. Called once at startup."""
        ...

    @abstractmethod
    def release(self) -> None:
        """Release the sleep lock. Safe to call multiple times."""
        ...

    @abstractmethod
    def name(self) -> str:
        """Human-readable backend identifier for status messages."""
        ...