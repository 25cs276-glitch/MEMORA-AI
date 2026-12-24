export default function DuplicateMemoryReview({ review, onSelect, onRetry }) {
  if (!review) return null;
  const conflict = review.reason === "exact_problem_with_conflicting_or_multiple_solutions";
  return (
    <section className="duplicate-review" aria-labelledby="duplicate-review-title">
      <h3 id="duplicate-review-title">Review existing memories</h3>
      <p>{conflict
        ? "This exact problem already has a different solution. Compare the details and confirm only if a separate memory is warranted."
        : "Compare each candidate. Confirm only memories that describe a genuinely different problem."}</p>
      {review.loading && <p role="status">Loading memory details…</p>}
      {review.ids.map((id) => {
        const memory = review.details[id];
        return (
          <article className="duplicate-candidate" key={id}>
            <h4>Memory #{id}{memory?.title ? ` — ${memory.title}` : ""}</h4>
            {memory && <>
              <p><strong>Category</strong> {memory.category || "Uncategorized"}</p>
              <p><strong>Problem</strong> {memory.problem_pattern || "Not provided"}</p>
              <p className="duplicate-solution"><strong>Approved solution</strong> {memory.solution || "Not provided"}</p>
              <label className="duplicate-confirm">
                <input type="checkbox" checked={review.confirmedIds.includes(id)}
                  onChange={(event) => onSelect(id, event.target.checked)} />
                This is a distinct problem
              </label>
            </>}
            {review.errors[id] && <p role="alert">{review.errors[id]}</p>}
          </article>
        );
      })}
      {Object.keys(review.errors).length > 0 && <button type="button" className="secondary-button"
        onClick={onRetry} disabled={review.loading}>Retry loading details</button>}
      <p>Approval is available after every candidate is reviewed and confirmed distinct.</p>
    </section>
  );
}
