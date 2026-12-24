import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  duplicateReviewFromError, updateDistinctSelection, canSubmitDuplicateReview, feedbackPayload,
} from "../src/duplicateReview.js";

const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom" });
after(() => server.close());
const similar = { status: 409, detail: {
  reason: "similar_problem_requires_review", memory_ids: [12, 34], message: "Review existing memories.",
} };
const loaded = () => ({ ...duplicateReviewFromError(similar), loading: false, details: {
  12: { id: 12, title: "Printer jam", category: "Hardware", problem_pattern: "Paper stuck", solution: "Clear tray" },
  34: { id: 34, title: "Printer feed", category: "Hardware", problem_pattern: "Paper slips", solution: "Check rollers" },
} });

test("only recognized structured 409 responses start review", () => {
  const review = duplicateReviewFromError(similar);
  assert.deepEqual(review.ids, [12, 34]);
  assert.equal(review.loading, true);
  assert.equal(duplicateReviewFromError({ status: 409, detail: "Conflict" }), null);
  assert.equal(duplicateReviewFromError({ ...similar, status: 500 }), null);
  assert.equal(duplicateReviewFromError({ status: 409, detail: { ...similar.detail, memory_ids: ["12"] } }), null);
});

test("distinct selections gate approval and produce the exact payload", () => {
  let review = loaded();
  assert.equal(canSubmitDuplicateReview(review), false);
  assert.throws(() => feedbackPayload("accepted", "Fix", "", review));
  review = updateDistinctSelection(review, 12, true);
  assert.equal(canSubmitDuplicateReview(review), false);
  review = updateDistinctSelection(review, 34, true);
  assert.deepEqual(feedbackPayload("accepted", " Fix ", "", review), {
    action: "accepted", solution_text: "Fix", reason: null, confirmed_distinct_memory_ids: [12, 34],
  });
  assert.equal(canSubmitDuplicateReview(updateDistinctSelection(review, 12, false)), false);
});

test("conflicting exact solutions require explicit confirmation", () => {
  const conflict = { ...similar, detail: { ...similar.detail,
    reason: "exact_problem_with_conflicting_or_multiple_solutions" } };
  let review = { ...duplicateReviewFromError(conflict), loading: false, details: loaded().details };
  assert.throws(() => feedbackPayload("accepted", "Fix", "", review));
  review = updateDistinctSelection(updateDistinctSelection(review, 12, true), 34, true);
  assert.equal(canSubmitDuplicateReview(review), true);
  assert.deepEqual(feedbackPayload("accepted", "Fix", "", review).confirmed_distinct_memory_ids, [12, 34]);
  assert.deepEqual(feedbackPayload("rejected", "Suggestion", " Needs work ", review), {
    action: "rejected", solution_text: "Suggestion", reason: "Needs work",
  });
});

test("missing details block approval and later conflicts retain prior confirmations", () => {
  const review = updateDistinctSelection(loaded(), 12, true);
  const next = duplicateReviewFromError({ status: 409, detail: {
    ...similar.detail, memory_ids: [56],
  } }, review);
  assert.deepEqual(next.ids, [12, 34, 56]);
  assert.deepEqual(next.confirmedIds, [12]);
  assert.equal(canSubmitDuplicateReview({ ...next, loading: false }), false);
});

test("candidate details and conflict guidance render accessibly", async () => {
  const { default: Component } = await server.ssrLoadModule("/src/components/DuplicateMemoryReview.jsx");
  const html = renderToStaticMarkup(React.createElement(Component, { review: loaded() }));
  assert.match(html, /Printer jam/);
  assert.match(html, /Paper stuck/);
  assert.match(html, /Clear tray/);
  assert.match(html, /type="checkbox"/);
  const conflict = { ...loaded(), reason: "exact_problem_with_conflicting_or_multiple_solutions" };
  const conflictHtml = renderToStaticMarkup(React.createElement(Component, { review: conflict }));
  assert.match(conflictHtml, /different solution/);
  assert.match(conflictHtml, /type="checkbox"/);
});

test("API preserves structured errors, submits payload, and permits retry", async () => {
  const { api } = await server.ssrLoadModule("/src/api.js");
  const originalFetch = globalThis.fetch;
  const originalStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => "", removeItem: () => {} };
  const calls = [];
  globalThis.fetch = async (_url, options) => {
    calls.push(JSON.parse(options.body));
    return calls.length === 1
      ? Response.json({ detail: similar.detail }, { status: 409 })
      : Response.json({ message: "Approved", memory_id: 99 });
  };
  try {
    await assert.rejects(api.submitFeedback(1, feedbackPayload("accepted", "Fix", "", null)), (error) => {
      assert.equal(error.message, similar.detail.message);
      assert.equal(duplicateReviewFromError(error).reason, similar.detail.reason);
      return true;
    });
    let review = updateDistinctSelection(loaded(), 12, true);
    review = updateDistinctSelection(review, 34, true);
    assert.equal((await api.submitFeedback(1, feedbackPayload("accepted", "Fix", "", review))).memory_id, 99);
    assert.deepEqual(calls[1].confirmed_distinct_memory_ids, [12, 34]);
    assert.equal(calls[0].confirmed_distinct_memory_ids, undefined);
  } finally {
    globalThis.fetch = originalFetch;
    globalThis.localStorage = originalStorage;
  }
});

test("normal approval and rejection retain their existing payloads", () => {
  assert.deepEqual(feedbackPayload("accepted", " Fix ", "", null), {
    action: "accepted", solution_text: "Fix", reason: null,
  });
  assert.deepEqual(feedbackPayload("rejected", "Suggestion", "Incomplete", null), {
    action: "rejected", solution_text: "Suggestion", reason: "Incomplete",
  });
});

test("network and validation failures remain actionable on retry", async () => {
  const { api } = await server.ssrLoadModule("/src/api.js");
  const originalFetch = globalThis.fetch;
  const originalStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => "", removeItem: () => {} };
  let attempts = 0;
  globalThis.fetch = async () => {
    attempts += 1;
    if (attempts === 1) throw new Error("Network unavailable");
    if (attempts === 2) return Response.json({ detail: [{ msg: "Solution is required" }] }, { status: 422 });
    return Response.json({ message: "Rejected" });
  };
  try {
    const payload = feedbackPayload("rejected", "", "Needs work", null);
    await assert.rejects(api.submitFeedback(1, payload), /Network unavailable/);
    await assert.rejects(api.submitFeedback(1, payload), /Solution is required/);
    assert.equal((await api.submitFeedback(1, payload)).message, "Rejected");
  } finally {
    globalThis.fetch = originalFetch;
    globalThis.localStorage = originalStorage;
  }
});

test("failed detail loads show a retry and cannot authorize approval", async () => {
  const { default: Component } = await server.ssrLoadModule("/src/components/DuplicateMemoryReview.jsx");
  const review = { ...loaded(), details: {}, errors: { 12: "Could not load this memory. Retry before confirming." } };
  assert.equal(canSubmitDuplicateReview(review), false);
  const html = renderToStaticMarkup(React.createElement(Component, { review }));
  assert.match(html, /Retry loading details/);
  assert.match(html, /role="alert"/);
});
