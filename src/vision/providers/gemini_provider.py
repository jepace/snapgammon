import io
import logging

from PIL import Image

from .base import BoardAnalyzerProvider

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
        # Let the model reason freely before answering — forcing immediate JSON
        # (response_schema) denies it the scratchpad it needs to count stacks.
        # _extract_json() pulls the JSON block out of the surrounding prose.
        response = self._client.models.generate_content(
            model=self._model_name,
            contents=[prompt, image_part],
        )
        return response.text
