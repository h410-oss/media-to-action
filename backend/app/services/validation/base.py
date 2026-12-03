from abc import ABC, abstractmethod

from pydantic import BaseModel

from backend.app.schemas.domain import NormalizedDocument


class BaseAnalysisValidator(ABC):
    @abstractmethod
    def validate(self, document: NormalizedDocument, analysis: BaseModel) -> BaseModel:
        """Review an extraction and return the result with validation metadata or edits."""
