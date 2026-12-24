const reasons = new Set([
  "similar_problem_requires_review",
  "exact_problem_with_conflicting_or_multiple_solutions",
]);

export function duplicateReviewFromError(error, previous = null) {
  const detail = error?.detail;
  if (error?.status !== 409 || !reasons.has(detail?.reason) ||
      !Array.isArray(detail.memory_ids) || !detail.memory_ids.length ||
      !detail.memory_ids.every((id) => Number.isSafeInteger(id) && id > 0)) return null;
  const sameReview = previous?.reason === detail.reason;
  const ids = [...new Set([...(sameReview ? previous.ids : []), ...detail.memory_ids])];
  return {
    reason: detail.reason,
    message: typeof detail.message === "string" ? detail.message : "Review existing memories.",
    ids,
    confirmedIds: sameReview ? previous.confirmedIds : [],
    details: sameReview ? previous.details : {},
    errors: {},
    loading: true,
  };
}

export function updateDistinctSelection(review, id, checked) {
  if (!review || !reasons.has(review.reason) ||
      !review.ids.includes(id) || !review.details[id]) return review;
  const selected = new Set(review.confirmedIds);
  if (checked) selected.add(id);
  else selected.delete(id);
  return { ...review, confirmedIds: [...selected] };
}

export function canSubmitDuplicateReview(review) {
  if (!review) return true;
  return reasons.has(review.reason) && !review.loading &&
    review.ids.every((id) => review.details[id] && review.confirmedIds.includes(id));
}

export function feedbackPayload(action, solution, reason, review) {
  if (action === "accepted" && !canSubmitDuplicateReview(review)) {
    throw new Error("Resolve the duplicate-memory review before approving.");
  }
  const payload = {
    action,
    solution_text: action === "accepted" ? solution.trim() : solution || "",
    reason: action === "rejected" ? reason.trim() : null,
  };
  if (action === "accepted" && review) {
    payload.confirmed_distinct_memory_ids = [...review.confirmedIds];
  }
  return payload;
}
