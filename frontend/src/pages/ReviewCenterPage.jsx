import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { getStatusLabel, isReviewerRole } from "../constants";

export default function ReviewCenterPage({
  currentUser,
  onReviewCompleted,
  onInspectActivities,
}) {
  const [tab, setTab] = useState("pending");
  const [pending, setPending] = useState([]);
  const [history, setHistory] = useState([]);
  const [selected, setSelected] = useState(null);
  const [editedSolution, setEditedSolution] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [statusMessage, setStatusMessage] = useState("");

  const canApprove = isReviewerRole(currentUser?.role);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [pendingList, historyList] = await Promise.all([
        api.getPendingReviews(),
        api.getReviewHistory(),
      ]);
      setPending(pendingList);
      setHistory(historyList);
      if (pendingList.length > 0) {
        const first = pendingList[0];
        setSelected((prev) => {
          const match = prev && pendingList.find((item) => item.id === prev.id);
          const target = match || first;
          setEditedSolution(target.suggested_solution || "");
          return target;
        });
      } else {
        setSelected(null);
        setEditedSolution("");
      }
    } catch (err) {
      setError(err.message || "Failed to load human review queue.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [pendingList, historyList] = await Promise.all([
          api.getPendingReviews(),
          api.getReviewHistory(),
        ]);
        if (!active) return;
        setPending(pendingList);
        setHistory(historyList);
        if (pendingList.length > 0) {
          setSelected(pendingList[0]);
          setEditedSolution(pendingList[0].suggested_solution || "");
        }
      } catch (err) {
        if (active) setError(err.message || "Failed to load human review queue.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleSelectTicket = (ticket) => {
    setSelected(ticket);
    setEditedSolution(ticket.suggested_solution || "");
    setRejectionReason("");
    setStatusMessage("");
  };

  const handleDecision = async (action) => {
    if (!selected || submitting) return;
    if (!canApprove) {
      setStatusMessage("Error: Only Reviewers or Administrators can approve or reject solutions.");
      return;
    }

    if (action === "accepted" && !editedSolution.trim()) {
      setStatusMessage("Error: Provide a reviewed solution before approving.");
      return;
    }

    if (action === "rejected" && !rejectionReason.trim()) {
      setStatusMessage("Error: Enter a rejection reason before rejecting.");
      return;
    }

    setSubmitting(true);
    setStatusMessage("");
    try {
      const data = await api.submitFeedback(selected.id, {
        action,
        solution_text: action === "accepted" ? editedSolution.trim() : selected.suggested_solution || "",
        reason: action === "rejected" ? rejectionReason.trim() : null,
      });

      setStatusMessage(
        action === "accepted"
          ? `${data.message} (Memory #${data.memory_id}${
              data.meko_write_status
                ? `; Meko write ${data.meko_write_status}`
                : ""
            })`
          : data.message
      );
      setRejectionReason("");
      await loadData();
      if (onReviewCompleted) onReviewCompleted();
    } catch (err) {
      setStatusMessage(`Error: ${err.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">HUMAN-IN-THE-LOOP</p>
          <h1>Human Review Center</h1>
          <p className="page-subtitle">
            Review, edit, approve, or reject AI-suggested solutions before they enter
            verified collective memory.
          </p>
        </div>
        <div className="auth-tabs compact-tabs">
          <button
            type="button"
            className={`auth-tab ${tab === "pending" ? "active" : ""}`}
            onClick={() => setTab("pending")}
          >
            Pending ({pending.length})
          </button>
          <button
            type="button"
            className={`auth-tab ${tab === "history" ? "active" : ""}`}
            onClick={() => setTab("history")}
          >
            Review History ({history.length})
          </button>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {!canApprove && (
        <div className="result-message result-warning">
          Signed in as <strong>{currentUser?.role}</strong>. Approval and rejection
          actions require the <strong>Reviewer</strong> or{" "}
          <strong>Administrator</strong> role.
        </div>
      )}

      {statusMessage && (
        <div
          className={`result-message ${
            statusMessage.startsWith("Error:") ? "result-warning" : "result-success"
          }`}
        >
          {statusMessage}
        </div>
      )}

      {tab === "pending" ? (
        loading ? (
          <div className="content-card">
            <div className="empty-state">Loading pending reviews...</div>
          </div>
        ) : pending.length === 0 ? (
          <div className="content-card">
            <div className="empty-state">
              No tickets currently require human review.
            </div>
          </div>
        ) : (
          <section className="review-layout">
            <div className="content-card review-queue">
              <div className="section-heading compact-heading">
                <div>
                  <p className="eyebrow">QUEUE</p>
                  <h2>Pending Tickets</h2>
                </div>
              </div>
              <div className="compact-list">
                {pending.map((item) => (
                  <button
                    type="button"
                    key={item.id}
                    className={`queue-item ${
                      selected?.id === item.id ? "active" : ""
                    }`}
                    onClick={() => handleSelectTicket(item)}
                  >
                    <div className="queue-item-top">
                      <strong>#{item.id}</strong>
                      <span className="priority-badge">
                        {item.priority || "Medium"}
                      </span>
                    </div>
                    <p>{item.title}</p>
                    <span>{item.category}</span>
                  </button>
                ))}
              </div>
            </div>

            {selected && (
              <div className="content-card review-detail">
                <div className="section-heading">
                  <div>
                    <p className="eyebrow">TICKET #{selected.id}</p>
                    <h2>{selected.title}</h2>
                  </div>
                  <span className={`status-badge status-${selected.status}`}>
                    {getStatusLabel(selected.status)}
                  </span>
                </div>

                <div className="result-meta">
                  <div>
                    <span>Category</span>
                    <strong>{selected.category}</strong>
                  </div>
                  <div>
                    <span>Priority</span>
                    <strong>{selected.priority || "Medium"}</strong>
                  </div>
                  <div>
                    <span>Solution Source</span>
                    <strong>
                      {selected.latest_solution?.source ||
                        selected.solution_details?.source ||
                        "Unknown"}
                    </strong>
                  </div>
                  <div>
                    <span>Similarity</span>
                    <strong>
                      {selected.latest_solution?.similarity_score != null
                        ? `${(
                            Number(selected.latest_solution.similarity_score) *
                            100
                          ).toFixed(1)}%`
                        : "N/A"}
                    </strong>
                  </div>
                </div>

                <div className="memory-detail">
                  <h4>Reported Problem</h4>
                  <p>{selected.description}</p>
                </div>

                <div className="ticket-form review-editor">
                  <div className="form-field">
                    <label htmlFor="review-solution-edit">
                      Editable Solution (Approved text becomes Collective Memory)
                    </label>
                    <textarea
                      id="review-solution-edit"
                      rows={8}
                      value={editedSolution}
                      onChange={(e) => setEditedSolution(e.target.value)}
                      disabled={!canApprove || submitting}
                      placeholder="Edit or write the verified troubleshooting solution..."
                    />
                  </div>

                  <div className="form-field">
                    <label htmlFor="review-reject-reason">
                      Rejection Reason (Required if rejecting)
                    </label>
                    <input
                      id="review-reject-reason"
                      value={rejectionReason}
                      onChange={(e) => setRejectionReason(e.target.value)}
                      disabled={!canApprove || submitting}
                      placeholder="e.g. Steps are incomplete or do not address the root cause"
                    />
                  </div>

                  <div className="form-actions">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => onInspectActivities(selected.id)}
                    >
                      View Agent Activity →
                    </button>
                    {canApprove && (
                      <div className="row-actions">
                        <button
                          type="button"
                          className="danger-button"
                          disabled={submitting || !rejectionReason.trim()}
                          onClick={() => handleDecision("rejected")}
                        >
                          Reject Solution
                        </button>
                        <button
                          type="button"
                          className="primary-button"
                          disabled={submitting || !editedSolution.trim()}
                          onClick={() => handleDecision("accepted")}
                        >
                          {submitting ? "Saving..." : "✓ Approve & Store Memory"}
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </section>
        )
      ) : (
        <section className="content-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">AUDIT TRAIL</p>
              <h2>Approval & Rejection History</h2>
            </div>
          </div>
          {history.length === 0 ? (
            <div className="empty-state">No review decisions recorded yet.</div>
          ) : (
            <div className="ticket-list">
              {history.map((row) => (
                <article className="ticket-item" key={row.solution_id}>
                  <div className="ticket-main">
                    <div className="ticket-title-row">
                      <h3>
                        Ticket #{row.ticket_id} — {row.ticket_title}
                      </h3>
                      <span
                        className={`status-badge ${
                          row.review_status === "approved"
                            ? "status-resolved"
                            : "status-needs_human_review"
                        }`}
                      >
                        {row.review_status}
                      </span>
                    </div>
                    <p className="ticket-description">
                      {row.rejection_reason
                        ? `Rejection Reason: ${row.rejection_reason}`
                        : row.solution_text}
                    </p>
                    <div className="ticket-meta">
                      <span>Reviewer: {row.reviewer_username || "Legacy"}</span>
                      <span>Category: {row.ticket_category}</span>
                      <span>
                        Reviewed:{" "}
                        {row.reviewed_at
                          ? new Date(row.reviewed_at).toLocaleString()
                          : "-"}
                      </span>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      )}
    </>
  );
}
