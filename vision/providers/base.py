from abc import ABC, abstractmethod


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
