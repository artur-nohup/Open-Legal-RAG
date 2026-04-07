from __future__ import annotations

import contextlib
import sys
import types
from pathlib import Path


APPLICATIONS_DIR = Path(__file__).resolve().parents[2]
SHARED_DIR = APPLICATIONS_DIR / "shared"

for candidate in (APPLICATIONS_DIR, SHARED_DIR):
    candidate_str = str(candidate)
    if candidate_str not in sys.path:
        sys.path.insert(0, candidate_str)


if "sentry_sdk" not in sys.modules:
    sentry_sdk = types.ModuleType("sentry_sdk")

    class _Span:
        def set_data(self, *_args, **_kwargs):
            return None

    @contextlib.contextmanager
    def start_span(*_args, **_kwargs):
        yield _Span()

    sentry_sdk.start_span = start_span
    sentry_sdk.flush = lambda *args, **kwargs: None
    sentry_sdk.capture_exception = lambda *args, **kwargs: None
    sentry_sdk.metrics = types.SimpleNamespace(
        distribution=lambda *args, **kwargs: None,
        count=lambda *args, **kwargs: None,
        gauge=lambda *args, **kwargs: None,
    )
    sys.modules["sentry_sdk"] = sentry_sdk


if "openai" not in sys.modules:
    openai = types.ModuleType("openai")

    class _OpenAI:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class _OpenAIError(Exception):
        retry_after = None

    openai.OpenAI = _OpenAI
    openai.RateLimitError = _OpenAIError
    openai.APITimeoutError = _OpenAIError
    openai.APIConnectionError = _OpenAIError
    openai.InternalServerError = _OpenAIError
    sys.modules["openai"] = openai


if "tenacity" not in sys.modules:
    tenacity = types.ModuleType("tenacity")

    class Retrying:
        def __init__(self, *args, **kwargs):
            pass

        def __call__(self, fn, *args, **kwargs):
            return fn(*args, **kwargs)

    tenacity.Retrying = Retrying
    tenacity.retry_if_exception_type = lambda *args, **kwargs: None
    tenacity.stop_after_delay = lambda *args, **kwargs: None
    tenacity.wait_random_exponential = lambda *args, **kwargs: None
    tenacity.before_sleep_log = lambda *args, **kwargs: (lambda *_a, **_k: None)
    sys.modules["tenacity"] = tenacity


if "fuzzywuzzy" not in sys.modules:
    fuzzywuzzy = types.ModuleType("fuzzywuzzy")
    fuzzywuzzy.fuzz = types.SimpleNamespace(ratio=lambda left, right: 100 if left == right else 0)
    sys.modules["fuzzywuzzy"] = fuzzywuzzy
