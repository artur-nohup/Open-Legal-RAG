import assert from "node:assert/strict";
import test from "node:test";

import {
  saveSearchReview,
  saveSearchReviewSchema,
  searchReviewInternals,
} from "../src/tools/save-search-review.js";

test("search review requires at least one detail field beyond the summary", () => {
  assert.throws(
    () =>
      saveSearchReviewSchema.parse({
        search_goal: "Check whether the main contract index covers termination questions",
        outcome: "found",
        categories: ["coverage"],
        summary: "The search completed successfully.",
      }),
    /include at least one of learnings, missing_or_weaknesses, suggested_changes, or remarks/
  );
});

test("payload preserves missing coverage reviews for the dedicated review table", () => {
  const parsed = saveSearchReviewSchema.parse({
    search_goal: "Find supplier penalty clauses",
    outcome: "not_found",
    target_indexes: [" contracts-v1 ", "contracts-v1", "policies-v2"],
    categories: ["coverage", "index_selection"],
    summary: "The expected material was not present in the searched indices.",
    missing_or_weaknesses: "The likely source material is missing from the active contract index.",
    remarks: "The policies index had adjacent material but not the requested type.",
  });

  const payload = searchReviewInternals.buildPayload(parsed);

  assert.deepEqual(payload, {
    title: "Not found: The expected material was not present in the searched indices. (contracts-v1, policies-v2)",
    search_goal: "Find supplier penalty clauses",
    outcome: "not_found",
    target_indexes: ["contracts-v1", "policies-v2"],
    categories: ["coverage", "index_selection"],
    summary: "The expected material was not present in the searched indices.",
    learnings: null,
    missing_or_weaknesses: "The likely source material is missing from the active contract index.",
    suggested_changes: null,
    remarks: "The policies index had adjacent material but not the requested type.",
    metadata: null,
    source: "model",
  });
});

test("payload preserves successful learnings for the dedicated review table", () => {
  const parsed = saveSearchReviewSchema.parse({
    search_goal: "Verify whether warranty questions are served well by the NDA index",
    outcome: "found",
    target_indexes: ["nda_docs"],
    categories: ["coverage", "metadata"],
    summary: "The index returned the expected material consistently.",
    learnings: "The index already covers this question type well when filename filtering is left broad.",
    remarks: "No index change appears necessary.",
    metadata: {
      result_count: 6,
      filter_strategy: "broad filename scope",
    },
  });

  const payload = searchReviewInternals.buildPayload(parsed);

  assert.deepEqual(payload, {
    title: "Found: The index returned the expected material consistently. (nda_docs)",
    search_goal: "Verify whether warranty questions are served well by the NDA index",
    outcome: "found",
    target_indexes: ["nda_docs"],
    categories: ["coverage", "metadata"],
    summary: "The index returned the expected material consistently.",
    learnings: "The index already covers this question type well when filename filtering is left broad.",
    missing_or_weaknesses: null,
    suggested_changes: null,
    remarks: "No index change appears necessary.",
    metadata: {
      result_count: 6,
      filter_strategy: "broad filename scope",
    },
    source: "model",
  });
});

test("save_search_review posts the generated payload to search reviews", async () => {
  let capturedPath = "";
  let capturedBody: unknown = null;

  const client = {
    async post<T>(path: string, body?: unknown): Promise<T> {
      capturedPath = path;
      capturedBody = body;
      return {
        id: 17,
        outcome: "found",
        title: "Saved review",
      } as T;
    },
  };

  const parsed = saveSearchReviewSchema.parse({
    search_goal: "Check ranking stability for renewal clauses",
    outcome: "found",
    categories: ["ranking"],
    summary: "Ranking was stable for the expected clause family.",
    learnings: "Broad semantic phrasing worked better than exact keywords here.",
  });

  const result = await saveSearchReview(client, parsed);

  assert.equal(capturedPath, "/api/search-reviews");
  assert.deepEqual(capturedBody, {
    title: "Found: Ranking was stable for the expected clause family.",
    search_goal: "Check ranking stability for renewal clauses",
    outcome: "found",
    target_indexes: [],
    categories: ["ranking"],
    summary: "Ranking was stable for the expected clause family.",
    learnings: "Broad semantic phrasing worked better than exact keywords here.",
    missing_or_weaknesses: null,
    suggested_changes: null,
    remarks: null,
    metadata: null,
    source: "model",
  });
  assert.deepEqual(result, {
    content: [
      {
        type: "text",
        text: JSON.stringify(
          {
            id: 17,
            outcome: "found",
            title: "Saved review",
          },
          null,
          2
        ),
      },
    ],
  });
});
