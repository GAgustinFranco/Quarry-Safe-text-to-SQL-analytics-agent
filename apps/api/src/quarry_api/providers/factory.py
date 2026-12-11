"""Pick the LLM and embedder from settings (LLM_PROVIDER / EMBEDDING_PROVIDER env vars)."""

import httpx
from pydantic import SecretStr

from quarry_api.config import Settings
from quarry_api.providers import gemini, groq, ollama
from quarry_api.providers.base import CallContext, LLMProvider, Pricing, UsageTracker
from quarry_api.providers.embeddings import Embedder, FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.providers.http import JsonPoster, RateLimiter, RetryPolicy

# Conservative pacing under the free-tier request-per-minute caps; local Ollama needs none.
DEFAULT_RPM: dict[str, float | None] = {"ollama": None, "gemini": 10.0, "groq": 30.0}
DEFAULT_MODELS = {
    "ollama": ollama.DEFAULT_MODEL,
    "gemini": gemini.DEFAULT_MODEL,
    "groq": groq.DEFAULT_MODEL,
}


def _require(key: SecretStr, env_var: str) -> SecretStr:
    if not key.get_secret_value():
        raise ValueError(f"{env_var} is required for this LLM_PROVIDER")
    return key


def create_llm(
    settings: Settings, client: httpx.AsyncClient, *, tracker: UsageTracker | None = None
) -> LLMProvider:
    """Build the configured provider. The caller owns ``client`` (and closes it)."""
    tracker = tracker or UsageTracker()
    provider = settings.llm_provider
    if provider == "fake":
        return FakeLLM(tracker=tracker)

    rpm = settings.llm_requests_per_minute or DEFAULT_RPM[provider]
    poster = JsonPoster(
        client,
        policy=RetryPolicy(max_retries=settings.llm_max_retries),
        limiter=RateLimiter(rpm) if rpm else None,
    )
    ctx = CallContext(
        provider=provider,
        model=settings.llm_model or DEFAULT_MODELS[provider],
        pricing=Pricing(settings.llm_input_cost_per_mtok, settings.llm_output_cost_per_mtok),
        tracker=tracker,
    )
    if provider == "ollama":
        return ollama.OllamaLLM(poster, ctx, settings.ollama_base_url)
    if provider == "gemini":
        return gemini.GeminiLLM(poster, ctx, _require(settings.gemini_api_key, "GEMINI_API_KEY"))
    return groq.GroqLLM(poster, ctx, _require(settings.groq_api_key, "GROQ_API_KEY"))


def create_embedder(settings: Settings, client: httpx.AsyncClient) -> Embedder:
    if settings.embedding_provider == "ollama":
        poster = JsonPoster(client, policy=RetryPolicy(max_retries=settings.llm_max_retries))
        return ollama.OllamaEmbedder(poster, settings.embedding_model, settings.ollama_base_url)
    return FakeEmbedder()


def create_http_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=settings.llm_timeout_s)
