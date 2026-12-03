from abc import ABC, abstractmethod
from dataclasses import dataclass

from backend.app.models.job import ActionItem, Job


class ProviderError(RuntimeError):
    pass


class TransientProviderError(ProviderError):
    pass


@dataclass(frozen=True)
class DestinationResult:
    item_id: str | None = None
    url: str | None = None
    number: int | None = None
    content: str | None = None


class BaseDestinationProvider(ABC):
    """Destination interface. Future integrations can implement this without changing the worker."""

    @abstractmethod
    def publish(self, job: Job, items: list[ActionItem]) -> list[DestinationResult]:
        """Publish reviewed items and return references or generated export content."""
