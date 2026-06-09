import base64
import logging

import anthropic

from .base import BoardAnalyzerProvider, BOARD_JSON_SCHEMA

log = logging.getLogger(__name__)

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
        messages = [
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
        ]
        # Force the exact schema so the model can't drift to a different JSON shape.
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=2048,
                system=SYSTEM,
                messages=messages,
                output_config={
                    "format": {"type": "json_schema", "schema": BOARD_JSON_SCHEMA}
                },
            )
        except (TypeError, anthropic.BadRequestError) as exc:
            # Older SDK / model without structured-output support — degrade gracefully.
            log.warning("Structured output unavailable (%s); falling back to plain prompt", exc)
            response = self._client.messages.create(
                model=self._model, max_tokens=2048, system=SYSTEM, messages=messages,
            )
        return next((b.text for b in response.content if b.type == "text"), "")
