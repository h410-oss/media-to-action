import json
import logging
from collections.abc import Iterator

from pydantic import BaseModel, ValidationError

from backend.app.core.config import get_settings
from backend.app.schemas.analysis import BriefingAnalysis, MeetingAnalysis
from backend.app.schemas.domain import Mode, NormalizedDocument, Segment
from backend.app.services.extraction.prompts import SYSTEM_PROMPTS, prompt_for, render_segments

logger = logging.getLogger(__name__)


class ExtractionError(RuntimeError):
    pass


class TransientExtractionError(ExtractionError):
    pass


def _chunks(segments: list[Segment], max_chars: int = 24_000) -> Iterator[list[Segment]]:
    current: list[Segment] = []
    size = 0
    for original in segments:
        piece_limit = max(1, max_chars - 80)
        count = (len(original.text) + piece_limit - 1) // piece_limit
        pieces = [original.text[index * piece_limit : (index + 1) * piece_limit] for index in range(count)]
        for index, text in enumerate(pieces):
            segment = original if count == 1 else original.model_copy(update={"id": f"{original.id}:part-{index + 1}", "text": text})
            segment_size = len(segment.text) + 80
            if current and size + segment_size > max_chars:
                yield current
                current, size = [], 0
            current.append(segment)
            size += segment_size
    if current:
        yield current


def _schema_for(mode: Mode) -> tuple[type[BaseModel], str]:
    if mode == Mode.MEETING:
        return MeetingAnalysis, "meeting_analysis"
    return BriefingAnalysis, "briefing_analysis"


def _call_groq(document: NormalizedDocument, segment_chunk: list[Segment]) -> BaseModel:
    settings = get_settings()
    if not settings.groq_api_key:
        raise ExtractionError("GROQ_API_KEY is required for extraction")
    try:
        from groq import Groq
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("Install the groq package to use LLM extraction") from exc

    result_model, schema_name = _schema_for(document.mode)
    client = Groq(api_key=settings.groq_api_key.get_secret_value())
    try:
        response = client.chat.completions.create(
            model=settings.groq_llm_model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPTS[document.mode]},
                {"role": "user", "content": prompt_for(document, render_segments(document.model_copy(update={"segments": segment_chunk})))},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": result_model.model_json_schema(),
                },
            },
            max_completion_tokens=4096,
        )
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status == 429 or (isinstance(status, int) and status >= 500) or exc.__class__.__name__.endswith(("ConnectionError", "Timeout")):
            raise TransientExtractionError(str(exc)) from exc
        raise ExtractionError(str(exc)) from exc

    choice = response.choices[0]
    if getattr(choice, "finish_reason", None) == "content_filter":
        raise ExtractionError("The source could not be processed by the extraction model")
    content = choice.message.content
    if not content:
        raise ExtractionError("The extraction model returned an empty response")
    try:
        return result_model.model_validate(json.loads(content))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ExtractionError(f"Structured extraction response was invalid: {exc}") from exc


def extract_document(document: NormalizedDocument) -> BaseModel:
    result_model, _name = _schema_for(document.mode)
    combined = {key: [] for key in result_model.model_fields if key != "summary"}
    summary_parts: list[str] = []
    segments = document.segments
    if not segments:
        segments = [Segment(id="source-00000", timestamp=None, speaker=None, text=document.raw_text)]
    for segment_chunk in _chunks(segments):
        result = _call_groq(document, segment_chunk)
        for name, items in result.model_dump().items():
            if name == "summary":
                if items.strip():
                    summary_parts.append(items.strip())
            else:
                combined[name].extend(items)
    combined["summary"] = "\n\n".join(dict.fromkeys(summary_parts))
    try:
        return result_model.model_validate(combined)
    except ValidationError as exc:
        logger.exception("Could not merge structured extraction chunks")
        raise ExtractionError(f"Merged extraction response was invalid: {exc}") from exc

