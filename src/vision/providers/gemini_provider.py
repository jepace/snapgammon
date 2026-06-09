import io
import logging

from PIL import Image

from .base import BoardAnalyzerProvider, BOARD_JSON_SCHEMA

log = logging.getLogger(__name__)


class GeminiProvider(BoardAnalyzerProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        from google import genai
        from google.genai import types

        self._client = genai.Client(api_key=api_key)
        self._model_name = model
        self._types = types

    @property
    def name(self) -> str:
        return f"Gemini / {self._model_name}"

    def analyze(self, image_bytes: bytes, prompt: str) -> str:
        img = Image.open(io.BytesIO(image_bytes))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        image_part = self._types.Part.from_bytes(
            data=buf.getvalue(),
            mime_type="image/jpeg",
        )
        # Force JSON output matching the canonical schema so the model can't drift.
        try:
            config = self._types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=BOARD_JSON_SCHEMA,
            )
            response = self._client.models.generate_content(
                model=self._model_name,
                contents=[prompt, image_part],
                config=config,
            )
        except Exception as exc:
            log.warning("Gemini structured output unavailable (%s); plain prompt", exc)
            response = self._client.models.generate_content(
                model=self._model_name,
                contents=[prompt, image_part],
            )
        return response.text
