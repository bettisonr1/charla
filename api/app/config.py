from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://charla:charla@localhost:5442/charla"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    # Haiku until the eval (api/evals) says otherwise; see docs/phase-2-evals.md.
    correction_model: str = "claude-haiku-5-5"
    # The learner-memory sweep (docs/phase-7-plan.md). Off the hot path; evals/patterns.py decides.
    memory_model: str = "claude-haiku-5-5"
    cors_origins: list[str] = ["http://localhost:5173"]

    # Voice (docs/phase-5-plan.md). "openai" calls OpenAI with openai_api_key; "fake" needs no key
    # and returns a canned transcript and a short tone, for local development and tests.
    stt_provider: str = "openai"
    tts_provider: str = "openai"
    # Chosen in the spike: the mini model with a verbatim prompt kept learners' mistakes best and
    # was fastest (docs/phase-5-plan.md, "Spike results").
    stt_model: str = "gpt-4o-mini-transcribe"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "coral"
    max_clip_bytes: int = 2_000_000
    openai_api_key: str = ""

    # Spike-only keys (evals/voice_spike.py), for comparing other vendors later.
    deepgram_api_key: str = ""
    elevenlabs_api_key: str = ""
    cartesia_api_key: str = ""
    azure_speech_key: str = ""
    azure_speech_region: str = ""


settings = Settings()
