from importlib import import_module

from backend.app.core.config import get_settings
from backend.app.services.validation.base import BaseAnalysisValidator


def get_analysis_validator() -> BaseAnalysisValidator:
    path = get_settings().analysis_validator_class
    module_name, separator, class_name = path.rpartition(".")
    if not separator:
        raise ValueError("ANALYSIS_VALIDATOR_CLASS must be a dotted Python class path")
    validator_class = getattr(import_module(module_name), class_name)
    if not issubclass(validator_class, BaseAnalysisValidator):
        raise TypeError(f"{path} must inherit BaseAnalysisValidator")
    return validator_class()
