import assert from "node:assert/strict";
import test from "node:test";

import { validateAnonymisationConfig } from "./rule-validation";

test("validateAnonymisationConfig rejects temperature", () => {
  assert.equal(
    validateAnonymisationConfig({ temperature: 0 }),
    'Anonymisation config does not support "temperature"',
  );
});

test("validateAnonymisationConfig accepts supported provider fields", () => {
  assert.equal(
    validateAnonymisationConfig({
      mode: "parallel_generic",
      parallel_workers: 4,
      llm_provider: "openai",
      llm_model: "gpt-5-nano",
      llm_api_key_env: "OPENAI_API_KEY",
      reasoning_effort: "low",
      include_regex: true,
      fuzzy_threshold: 85,
      max_chunk_chars: 16000,
      overlap_chars: 500,
    }),
    null,
  );
});

test("validateAnonymisationConfig requires custom endpoint and model", () => {
  assert.equal(
    validateAnonymisationConfig({ llm_provider: "custom", llm_model: "gpt-5-nano" }),
    'llm_provider "custom" requires llm_endpoint',
  );
});
