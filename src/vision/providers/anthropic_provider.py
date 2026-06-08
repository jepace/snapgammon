import base64

import anthropic

from .base import BoardAnalyzerProvider

SYSTEM = (
    "You are an expert backgammon analyst. When shown a photo of a backgammon board "
    "you return accurate JSON describing the position. You handle varied lighting, "
    "camera angles, and board designs."
)


class AnthropicProvider(BoardAnalyzerProvider):
    def __init__(self, api_key: str, model: str = "claude-opus-4-7"):
        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    @property
    def name(self) -> str:
        return f"Anthropic / {self._model}"

    def analyze(self, image_bytes: bytes, prompt: str) -> str:
        b64 = base64.standard_b64encode(image_bytes).decode()
        response = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            system=SYSTEM,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": b64,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        return response.content[0].text
