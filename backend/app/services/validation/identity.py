from pydantic import BaseModel

from backend.app.schemas.domain import NormalizedDocument
from backend.app.services.validation.base import BaseAnalysisValidator


class IdentityAnalysisValidator(BaseAnalysisValidator):
    """Phase 1 pass-through; Phase 2 can replace this with a verification agent."""

    def validate(self, document: NormalizedDocument, analysis: BaseModel) -> BaseModel:
        return analysis
