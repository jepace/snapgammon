import base64
import json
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
        # Force a tool call whose input_schema IS our board schema. Supported on every
        # SDK version (unlike output_config), and the returned tool input is guaranteed
        # to match the schema — no prose, no fence, no schema drift.
        response = self._client.messages.create(
            model=self._model,
            max_tokens=2048,
            system=SYSTEM,
            messages=messages,
            tools=[{
                "name": "report_board",
                "description": "Report the backgammon board position you read from the photo.",
                "input_schema": BOARD_JSON_SCHEMA,
            }],
            tool_choice={"type": "tool", "name": "report_board"},
        )
        for block in response.content:
            if getattr(block, "type", None) == "tool_use":
                return json.dumps(block.input)
        # Fallback: no tool block (shouldn't happen with forced tool_choice).
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), "")
        if not text:
            log.warning("No tool_use or text block in Anthropic response")
        return text
