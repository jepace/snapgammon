from abc import ABC, abstractmethod

# Canonical board-result schema, enforced via provider-native structured output
# so the model CANNOT drift to a different shape (no "points/color/count", no prose).
# Every object sets additionalProperties: false (required by Anthropic strict mode).
_POINT = {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}
BOARD_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "player1_color": {"type": "string"},
        "player2_color": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "dice": {"type": "string"},
        "cube": {"type": "integer"},
        "cube_owner": {"type": "string", "enum": ["p1", "p2", "center"]},
        "board": {
            "type": "object",
            "additionalProperties": False,
            "properties": {str(i): dict(_POINT) for i in range(1, 25)},
            "required": [str(i) for i in range(1, 25)],
        },
        "bar": dict(_POINT),
    },
    "required": [
        "player1_color", "player2_color", "confidence",
        "dice", "cube", "cube_owner", "board", "bar",
    ],
}


class BoardAnalyzerProvider(ABC):
    """Minimal interface for a vision provider.

    Implementations receive raw image bytes and a text prompt and return
    the model's raw text response. JSON parsing lives in the caller.
    """

    @abstractmethod
    def analyze(self, image_bytes: bytes, prompt: str) -> str: ...

    @property
    @abstractmethod
    def name(self) -> str: ...
