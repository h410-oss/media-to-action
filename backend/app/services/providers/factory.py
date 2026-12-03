from importlib import import_module

from backend.app.core.config import get_settings
from backend.app.services.providers.base import BaseDestinationProvider


def get_destination_provider() -> BaseDestinationProvider:
    path = get_settings().destination_provider_class
    module_name, separator, class_name = path.rpartition(".")
    if not separator:
        raise ValueError("DESTINATION_PROVIDER_CLASS must be a dotted Python class path")
    provider_class = getattr(import_module(module_name), class_name)
    if not issubclass(provider_class, BaseDestinationProvider):
        raise TypeError(f"{path} must inherit BaseDestinationProvider")
    return provider_class()
