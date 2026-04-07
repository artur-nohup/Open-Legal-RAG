"""LLM-based field extraction using OpenAI-compatible API.

Uses the openai Python package with configurable base_url so it can target
any OpenAI-compatible endpoint (OpenAI, Azure OpenAI, vLLM, Ollama, etc.).
"""

import json
import logging
import os

from openai import OpenAI, AzureOpenAI, RateLimitError, APITimeoutError, APIConnectionError, InternalServerError
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_delay,
    wait_random_exponential,
    before_sleep_log,
)
from rate_limiter import AdaptiveRateLimiter, estimate_tokens
from llm_span import llm_request_span

# Transient error types that should be retried via the queue (not marked as permanent failures)
TRANSIENT_ERRORS = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)

logger = logging.getLogger(__name__)

LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openai")  # "azure" or "openai"
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")


def create_llm_client() -> OpenAI:
    """Create an OpenAI-compatible client (Azure OpenAI or standard OpenAI)."""
    if LLM_PROVIDER == "azure":
        token_provider = get_bearer_token_provider(
            DefaultAzureCredential(),
            "https://cognitiveservices.azure.com/.default",
        )
        return AzureOpenAI(
            azure_endpoint=LLM_BASE_URL,
            azure_ad_token_provider=token_provider,
            api_version="2025-01-01-preview",
            max_retries=0,
        )
    return OpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY, max_retries=0)


def _before_sleep(limiter):
    """Create a before_sleep callback that records 429s on the rate limiter."""
    log_callback = before_sleep_log(logger, logging.WARNING)

    def callback(retry_state):
        exc = retry_state.outcome.exception()
        if limiter and isinstance(exc, RateLimitError):
            retry_after = getattr(exc, "retry_after", None) or 1.0
            limiter.record_429(retry_after)
        log_callback(retry_state)
    return callback


def _call_llm(client: OpenAI, model: str, system_prompt: str, user_content: str,
              limiter: AdaptiveRateLimiter | None = None):
    """Call LLM with rate limiting and raw response access."""
    estimated = estimate_tokens(system_prompt + user_content, completion_estimate=500)
    if limiter:
        limiter.acquire(estimated)

    kwargs = dict(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        response_format={"type": "json_object"},
    )
    if LLM_PROVIDER != "azure":
        kwargs["temperature"] = 0

    with llm_request_span(model) as rec:
        raw = client.chat.completions.with_raw_response.create(**kwargs)
        response = raw.parse()
        rec.record_usage(response.usage)

    if limiter:
        limiter.record_response(raw.headers, response.usage)

    return response


def extract_fields(client: OpenAI, extracted_text: str, config: dict,
                    limiter: AdaptiveRateLimiter | None = None) -> dict:
    """Extract structured fields from document text using LLM.

    Args:
        client: OpenAI-compatible client
        extracted_text: The full extracted text from Tika
        config: The field_extraction_config dict with 'fields' and 'max_input_chars'
        limiter: Optional adaptive rate limiter instance

    Returns:
        Dict with model, fields, stopped, stop_field, stop_value, input_chars,
        prompt_tokens, completion_tokens
    """
    fields = config.get("fields", [])
    max_input_chars = config.get("max_input_chars", 10000)

    # Truncate text
    truncated_text = extracted_text[:max_input_chars]

    # Build system prompt
    system_prompt = _build_system_prompt(fields)

    # Call LLM with JSON response format (retries handled by tenacity)
    retryer = Retrying(
        wait=wait_random_exponential(multiplier=1, max=120),
        stop=stop_after_delay(300),
        retry=retry_if_exception_type(TRANSIENT_ERRORS),
        before_sleep=_before_sleep(limiter),
        reraise=True,
    )
    response = retryer(
        _call_llm,
        client,
        model=LLM_MODEL,
        system_prompt=system_prompt,
        user_content=truncated_text,
        limiter=limiter,
    )

    # Parse response
    raw_output = response.choices[0].message.content or "{}"
    parsed_fields = json.loads(raw_output)

    # Check stop conditions
    stopped = False
    stop_field = None
    stop_value = None

    for field_def in fields:
        field_name = field_def["name"]
        field_stop_values = field_def.get("stop_values", [])
        if not field_stop_values:
            continue

        extracted_value = str(parsed_fields.get(field_name, ""))
        for sv in field_stop_values:
            if extracted_value.lower() == sv.lower():
                stopped = True
                stop_field = field_name
                stop_value = extracted_value
                break
        if stopped:
            break

    # Merge fixed metadata into extracted fields (only if not stopped).
    # Fixed metadata only adds new fields — it does NOT override LLM-extracted values.
    if not stopped:
        fixed = config.get("fixed_metadata")
        if fixed and isinstance(fixed, dict):
            for key, value in fixed.items():
                if key not in parsed_fields:
                    parsed_fields[key] = value

    return {
        "model": LLM_MODEL,
        "fields": parsed_fields,
        "stopped": stopped,
        "stop_field": stop_field,
        "stop_value": stop_value,
        "input_chars": len(truncated_text),
        "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
        "completion_tokens": response.usage.completion_tokens if response.usage else 0,
    }


def _build_system_prompt(fields: list[dict]) -> str:
    """Build the system prompt for field extraction."""
    field_descriptions = []
    for f in fields:
        desc = f"- **{f['name']}** ({f.get('data_type', f.get('type', 'string'))}): {f.get('description', '')}"
        if f.get("data_type", f.get("type", "string")) == "enum" and f.get("enum_options"):
            options = ", ".join(
                f'"{opt["value"]}" ({opt.get("description", "")})'
                for opt in f["enum_options"]
            )
            desc += f"\n  Options: {options}"
        field_descriptions.append(desc)

    fields_text = "\n".join(field_descriptions)

    return f"""You are a document field extraction system. Analyze the provided document text and extract the following fields. Return a JSON object with exactly these field names as keys.

## Fields to extract:

{fields_text}

## Rules:
- Return valid JSON with the exact field names specified above.
- For "string" fields, return a string value.
- For "number" fields, return a numeric value (integer or float).
- For "boolean" fields, return true or false.
- For "date" fields, return an ISO 8601 date string (YYYY-MM-DD).
- For "enum" fields, return exactly one of the specified option values.
- If a field cannot be determined from the document, return null for that field.
- Do not include any fields not listed above.
- Do not include explanations, only the JSON object."""
