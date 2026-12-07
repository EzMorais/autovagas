"""Camada de abstração e provedores de LLM."""

from autovagas.llm.base import FakeLLM, LLM, LLMError, LLMRateLimitError, RetryFallbackLLM
from autovagas.llm.factory import criar_llm_para_papel, criar_provedor

__all__ = [
    "FakeLLM",
    "LLM",
    "LLMError",
    "LLMRateLimitError",
    "RetryFallbackLLM",
    "criar_llm_para_papel",
    "criar_provedor",
]
