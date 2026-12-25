import { useState } from "react";
import { api } from "../api";
import {
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
  getStatusLabel,
  getMemorySourceLabel,
  isReviewerRole,
  isStaffRole,
} from "../constants";

const PIPELINE_STAGES = [
  "Ticket Analysis Agent",
  "Memory Retrieval Agent",
  "Solution Agent",
  "Verification Agent",
];

export default function SubmitTicketPage({
  currentUser,
  onTicketCreated,
  onNavigate,
  onInspectActivities,
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("General Support");
  const [priority, setPriority] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    setResult(null);

    try {
      const payload = {
        title,
        description,
        category,
        ...(priority ? { priority } : {}),
      };
      const data = await api.createTicket(payload);
      setResult(data);
      setTitle("");
      setDescription("");
      setCategory("General Support");
      setPriority("");
      if (onTicketCreated) onTicketCreated();
    } catch (err) {
      setError(err.message || "Ticket submission failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const analysis = result?.ticket_analysis;
  const verification = result?.verification;
  const canReview = isReviewerRole(currentUser?.role);
  const isStaff = isStaffRole(currentUser?.role);

  const matchLabel = () => {
    if (result?.similarity_score_kind === "postgres_exact_match") {
      return "Exact verified match";
    }
    if (result?.similarity_score_kind === "postgres_text_rank") {
      return result?.text_search_rank != null
        ? `Lexical rank ${Number(result.text_search_rank).toFixed(2)}`
        : "Lexical match";
    }
    if (result?.similarity_score != null) {
      return `${(Number(result.similarity_score) * 100).toFixed(1)}%`;
    }
    return "Not supplied";
  };

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">SUPPORT INTAKE</p>
          <h1>Submit Support Ticket</h1>
          <p className="page-subtitle">
            Submit an issue to run MEMORA AI classification, semantic memory lookup,
            solution generation, and verification.
          </p>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      <section className="content-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">NEW TICKET</p>
            <h2>Problem Details</h2>
            <p>
              Provide clear symptoms and any troubleshooting steps already tried.
            </p>
          </div>
          <div className="heading-icon">＋</div>
        </div>

        <form onSubmit={handleSubmit} className="ticket-form">
          <div className="form-field">
            <label htmlFor="submit-title">Ticket Title</label>
            <input
              id="submit-title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Campus Wi-Fi disconnects every 10 minutes on Windows laptop"
              minLength={3}
              required
            />
          </div>

          <div className="form-field">
            <label htmlFor="submit-description">Detailed Description</label>
            <textarea
              id="submit-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Describe error messages, affected devices, and actions you already attempted..."
              rows={5}
              minLength={5}
              required
            />
          </div>

          <div className="two-col-form">
            <div className="form-field">
              <label htmlFor="submit-category">Category</label>
              <select
                id="submit-category"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                {TICKET_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field">
              <label htmlFor="submit-priority">Priority (Optional)</label>
              <select
                id="submit-priority"
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
              >
                <option value="">Auto-detect via Ticket Analysis Agent</option>
                {TICKET_PRIORITIES.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {submitting && (
            <div className="stage-progress">
              <p className="eyebrow">PROCESSING PIPELINE</p>
              <div className="stage-chips">
                {PIPELINE_STAGES.map((stage) => (
                  <span className="stage-chip active" key={stage}>
                    ⟳ {stage}
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="form-actions">
            <span className="form-hint">
              AI solution generation may take several seconds when no verified memory matches.
            </span>
            <button
              className="primary-button"
              type="submit"
              disabled={submitting}
            >
              {submitting ? "Processing Pipeline..." : "Submit & Analyze Ticket →"}
            </button>
          </div>
        </form>
      </section>

      {result && (
        <section className="content-card result-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">PROCESSING RESULT</p>
              <h2>Ticket #{result.ticket_id} — {result.title}</h2>
            </div>
            <span className={`status-badge status-${result.status}`}>
              {getStatusLabel(result.status)}
            </span>
          </div>

          <div className="result-meta">
            <div>
              <span>Category</span>
              <strong>{result.category}</strong>
            </div>
            <div>
              <span>Priority</span>
              <strong>{result.priority}</strong>
            </div>
            <div>
              <span>Solution Source</span>
              <strong>{result.solution_source}</strong>
            </div>
            <div>
              <span>Memory Provider</span>
              <strong>
                {getMemorySourceLabel(result.memory_source)}
              </strong>
            </div>
            {isStaff && (
              <div>
                <span>Meko Status</span>
                <strong>{result.meko_status || "disabled"}</strong>
              </div>
            )}
            <div>
              <span>Memory Match</span>
              <strong>{matchLabel()}</strong>
            </div>
            <div>
              <span>Pipeline Time</span>
              <strong>{result.total_duration_ms ?? "-"} ms</strong>
            </div>
          </div>

          {result.agent_runs?.length > 0 && (
            <div className="stage-progress">
              <p className="eyebrow">AGENT EXECUTION STAGES</p>
              <div className="stage-chips">
                {result.agent_runs.map((run) => (
                  <span
                    className={`stage-chip status-${run.status}`}
                    key={run.agent_name}
                  >
                    {run.status === "error" ? "✕" : "✓"} {run.agent_name} (
                    {run.duration_ms} ms)
                  </span>
                ))}
              </div>
            </div>
          )}

          {analysis && (
            <div
              className={`result-message ${
                analysis.category_corrected ? "result-warning" : "result-success"
              }`}
            >
              <h3>
                {analysis.category_corrected
                  ? "Category Updated by Ticket Analysis Agent"
                  : "Ticket Analysis Completed"}
              </h3>
              <p>{analysis.category_correction_reason}</p>
              {analysis.priority_reason && (
                <p>
                  <strong>Priority Rationale:</strong> {analysis.priority_reason}
                </p>
              )}
              {(analysis.entities?.length > 0 || analysis.symptoms?.length > 0) && (
                <p>
                  <strong>Entities/Symptoms:</strong>{" "}
                  {[...(analysis.entities || []), ...(analysis.symptoms || [])].join(", ")}
                </p>
              )}
            </div>
          )}

          <div
            className={`result-message ${
              verification?.verified ? "result-success" : "result-warning"
            }`}
          >
            <h3>
              {verification?.verified
                ? "Verified Collective Memory Matched"
                : "Human Review Required"}
            </h3>
            {(result.matched_memory_title || result.meko_memory_id) && (
              <p>
                <strong>Matched Memory:</strong>{" "}
                {result.meko_memory_id
                  ? `Meko ${result.meko_memory_id}`
                  : `#${result.matched_memory_id}`}{" "}
                — {result.matched_memory_title}
              </p>
            )}
            <p>
              <strong>Verification Reason:</strong> {verification?.reason}
            </p>
            <p>
              <strong>Suggested Solution ({result.solution_source}):</strong>
            </p>
            <pre className="solution-pre">{result.suggested_solution}</pre>
          </div>

          <div className="form-actions">
            <button
              type="button"
              className="secondary-button"
              onClick={() => onInspectActivities(result.ticket_id)}
            >
              Inspect Agent Timeline →
            </button>
            {result.status === "needs_human_review" && canReview && (
              <button
                type="button"
                className="primary-button"
                onClick={() => onNavigate("review")}
              >
                Open in Human Review Center →
              </button>
            )}
          </div>
        </section>
      )}
    </>
  );
}
