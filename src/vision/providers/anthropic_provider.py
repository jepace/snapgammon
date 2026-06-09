import base64
import logging

import anthropic

from .base import BoardAnalyzerProvider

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
        # Let the model reason in free text before committing to counts — counting
        # stacked checkers needs a scratchpad. The prompt asks for a JSON block at the
        # end; _extract_json() pulls it out of whatever prose surrounds it.
        response = self._client.messages.create(
            model=self._model,
            max_tokens=16000,
            system=SYSTEM,
            messages=messages,
        )
        text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
        if not text:
            stop = getattr(response, "stop_reason", "?")
            kinds = [getattr(b, "type", "?") for b in response.content]
            log.warning("No text in Anthropic response (stop_reason=%s, blocks=%s)", stop, kinds)
        return text
