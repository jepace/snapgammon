import io

from PIL import Image

from .base import BoardAnalyzerProvider


class GeminiProvider(BoardAnalyzerProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.0-flash"):
        import google.generativeai as genai  # lazy import so missing package only errors when used

        genai.configure(api_key=api_key)
        self._model = genai.GenerativeModel(model)
        self._model_name = model

    @property
    def name(self) -> str:
        return f"Gemini / {self._model_name}"

    def analyze(self, image_bytes: bytes, prompt: str) -> str:
        img = Image.open(io.BytesIO(image_bytes))
        response = self._model.generate_content([prompt, img])
        return response.text
