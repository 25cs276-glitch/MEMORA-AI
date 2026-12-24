import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import {
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
  getStatusLabel,
  isStaffRole,
} from "../constants";

export default function TicketsPage({
  currentUser,
  initialTicketId,
  onInspectActivities,
  onTicketsChanged,
}) {
  const [tickets, setTickets] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [priorityFilter, setPriorityFilter] = useState("all");

  const [selectedDetail, setSelectedDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionMessage, setActionMessage] = useState("");

  const loadTickets = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.getTickets({
        q: search.trim() || undefined,
        status: statusFilter,
        category: categoryFilter,
        priority: priorityFilter,
      });
      setTickets(data);
    } catch (err) {
      setError(err.message || "Failed to load tickets.");
    } finally {
      setLoading(false);
    }
  }, [search, statusFilter, categoryFilter, priorityFilter]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const data = await api.getTickets({
          q: search.trim() || undefined,
          status: statusFilter,
          category: categoryFilter,
          priority: priorityFilter,
        });
        if (active) {
          setTickets(data);
          setError("");
        }
      } catch (err) {
        if (active) setError(err.message || "Failed to load tickets.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [search, statusFilter, categoryFilter, priorityFilter]);

  const openDetail = useCallback(async (ticketId) => {
    setDetailLoading(true);
    setActionMessage("");
    try {
      const detail = await api.getTicketDetail(ticketId);
      setSelectedDetail(detail);
    } catch (err) {
      setError(err.message || "Could not load ticket details.");
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!initialTicketId) return;
    let active = true;
    (async () => {
      try {
        const detail = await api.getTicketDetail(initialTicketId);
        if (active) {
          setSelectedDetail(detail);
          setActionMessage("");
        }
      } catch (err) {
        if (active) setError(err.message || "Could not load ticket details.");
      }
    })();
    return () => {
      active = false;
    };
  }, [initialTicketId]);

  const handleMarkResolved = async (ticketId) => {
    setActionMessage("");
    try {
      await api.updateTicket(ticketId, { status: "resolved" });
      setActionMessage("Ticket marked as resolved.");
      await loadTickets();
      await openDetail(ticketId);
      if (onTicketsChanged) onTicketsChanged();
    } catch (err) {
      setActionMessage(`Error: ${err.message}`);
    }
  };

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">SUPPORT MANAGEMENT</p>
          <h1>Ticket Management</h1>
          <p className="page-subtitle">
            Search, filter, and inspect ticket details, suggested solutions, and
            agent execution history.
          </p>
        </div>
        <div className="row-actions">
          <span className="total-pill">{tickets.length} ticket(s)</span>
          <button
            type="button"
            className="secondary-button"
            onClick={loadTickets}
            disabled={loading}
          >
            {loading ? "Refreshing..." : "↻ Refresh"}
          </button>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      <section className="content-card">
        <div className="ticket-toolbar">
          <input
            aria-label="Search tickets"
            className="search-input"
            type="search"
            placeholder="Search by title, description, or ticket ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select
            aria-label="Filter tickets by category"
            className="filter-select"
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value)}
          >
            <option value="all">All categories</option>
            {TICKET_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter tickets by status"
            className="filter-select"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="open">Open</option>
            <option value="needs_human_review">Needs Review</option>
            <option value="resolved">Resolved</option>
            <option value="closed">Closed</option>
          </select>
          <select
            aria-label="Filter tickets by priority"
            className="filter-select"
            value={priorityFilter}
            onChange={(e) => setPriorityFilter(e.target.value)}
          >
            <option value="all">All priorities</option>
            {TICKET_PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
          {(search || statusFilter !== "all" || categoryFilter !== "all" || priorityFilter !== "all") && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => {
                setSearch("");
                setStatusFilter("all");
                setCategoryFilter("all");
                setPriorityFilter("all");
              }}
            >
              Clear
            </button>
          )}
        </div>

        {loading ? (
          <div className="empty-state">Loading tickets...</div>
        ) : tickets.length === 0 ? (
          <div className="empty-state">No tickets match the selected filters.</div>
        ) : (
          <div className="ticket-list">
            {tickets.map((ticket) => (
              <article
                className={`ticket-item ${
                  selectedDetail?.id === ticket.id ? "selected-row" : ""
                }`}
                key={ticket.id}
              >
                <div className="ticket-main">
                  <div className="ticket-title-row">
                    <h3>{ticket.title}</h3>
                    <span className={`status-badge status-${ticket.status}`}>
                      {getStatusLabel(ticket.status)}
                    </span>
                    <span className="priority-badge">
                      {ticket.priority || "Medium"}
                    </span>
                  </div>
                  <p className="ticket-description">{ticket.description}</p>
                  <div className="ticket-meta">
                    <span>Ticket #{ticket.id}</span>
                    <span>{ticket.category}</span>
                    {ticket.latest_solution && (
                      <span>
                        Review: {ticket.latest_solution.review_status}
                      </span>
                    )}
                  </div>
                </div>
                <div className="row-actions">
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => openDetail(ticket.id)}
                  >
                    View Details →
                  </button>
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => onInspectActivities(ticket.id)}
                  >
                    Agent History
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {(detailLoading || selectedDetail) && (
        <section className="content-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">TICKET DETAIL</p>
              <h2>
                {detailLoading
                  ? "Loading ticket..."
                  : `#${selectedDetail.id} — ${selectedDetail.title}`}
              </h2>
            </div>
            {selectedDetail && (
              <button
                type="button"
                className="close-button"
                onClick={() => setSelectedDetail(null)}
              >
                ×
              </button>
            )}
          </div>

          {!detailLoading && selectedDetail && (
            <>
              <div className="result-meta">
                <div>
                  <span>Category</span>
                  <strong>{selectedDetail.category}</strong>
                </div>
                <div>
                  <span>Priority</span>
                  <strong>{selectedDetail.priority}</strong>
                </div>
                <div>
                  <span>Status</span>
                  <strong>{getStatusLabel(selectedDetail.status)}</strong>
                </div>
                <div>
                  <span>Review Status</span>
                  <strong>
                    {selectedDetail.latest_solution?.review_status || "pending"}
                  </strong>
                </div>
              </div>

              <div className="memory-detail">
                <h4>Ticket Description</h4>
                <p>{selectedDetail.description}</p>

                {selectedDetail.matched_memory && (
                  <>
                    <h4>Matched Collective Memory</h4>
                    <p>
                      #{selectedDetail.matched_memory.id} —{" "}
                      {selectedDetail.matched_memory.title} (Confidence:{" "}
                      {selectedDetail.matched_memory.confidence}%)
                    </p>
                  </>
                )}

                <h4>Suggested / Approved Solution</h4>
                {selectedDetail.latest_solution?.source && (
                  <p>
                    Memory source: <strong>{selectedDetail.latest_solution.source}</strong>
                  </p>
                )}
                <pre className="solution-pre">
                  {selectedDetail.latest_solution?.solution_text ||
                    selectedDetail.agent_solution_text ||
                    "No solution recorded yet."}
                </pre>

                {selectedDetail.latest_solution?.rejection_reason && (
                  <>
                    <h4>Rejection Reason</h4>
                    <p>{selectedDetail.latest_solution.rejection_reason}</p>
                  </>
                )}
              </div>

              {actionMessage && (
                <div
                  className={`result-message ${
                    actionMessage.startsWith("Error:")
                      ? "result-warning"
                      : "result-success"
                  }`}
                >
                  {actionMessage}
                </div>
              )}

              <div className="form-actions">
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => onInspectActivities(selectedDetail.id)}
                >
                  View Full Agent Execution History →
                </button>
                {selectedDetail.status === "open" &&
                  selectedDetail.latest_solution?.verified &&
                  (isStaffRole(currentUser?.role) ||
                    selectedDetail.created_by === currentUser?.id) && (
                    <button
                      type="button"
                      className="primary-button"
                      onClick={() => handleMarkResolved(selectedDetail.id)}
                    >
                      ✓ Mark Ticket Resolved
                    </button>
                  )}
              </div>
            </>
          )}
        </section>
      )}
    </>
  );
}
