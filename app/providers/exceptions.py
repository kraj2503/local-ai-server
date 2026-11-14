class LLMProviderError(Exception):
    """Base exception for LLM provider failures"""

class LLMConnectionError(LLMProviderError):
    """Raised when the LLM server cannot be reached."""

class LLMGenerationError(LLMProviderError):
    """Raised when model generation fails"""