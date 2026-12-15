from app.core.config import settings
from app.services import local_llm


def provider() -> str:
    if settings.llm_api_key.strip() or settings.llm_base_url.strip():
        return "remote"
    return "local" if local_llm.available() else "excerpts"


def get_client():
    if not settings.llm_api_key and not settings.llm_base_url:
        raise RuntimeError(
            "LLM is not configured. Set LLM_API_KEY, or set LLM_BASE_URL for an OpenAI-compatible local server such as Ollama."
        )
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError(
            "The openai Python package is not installed. Install backend/requirements.txt."
        ) from exc
    return OpenAI(
        api_key=settings.llm_api_key or "ollama",
        base_url=settings.llm_base_url or None,
        timeout=120.0,
        max_retries=1,
    )


def generate(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    *,
    schema: dict | None = None,
    language: str = "original",
) -> str:
    from fastapi import HTTPException

    if provider() == "local":
        # Place the instruction next to the output for structured quizzes and chapters.
        if language.casefold() == "hinglish" and schema and schema.get("items", {}).get("type") == "object":
            user_prompt += (
                "\nHar title, summary, sawaal, jawab aur explanation ko Hindi mein likho. "
                "Sirf English letters mein likhna hai (Hinglish). Hindi mein poore sentences banao, "
                "technical terms English mein rakho. JSON keys ko mat badalna."
            )
        return local_llm.complete(
            system_prompt,
            user_prompt,
            temperature,
            schema,
            roman=language.strip().casefold() in {"hinglish", "en", "english"},
        )
    try:
        client = get_client()
        response = client.chat.completions.create(
            model=settings.llm_model,
            temperature=temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content
    except Exception as exc:
        raise HTTPException(
            502, "Model request failed. Check the configured endpoint, model and credentials."
        ) from exc
    if not content:
        raise HTTPException(502, "The language model returned an empty response.")
    return content.strip()
