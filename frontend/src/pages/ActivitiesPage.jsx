import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { getActivityColor } from "../constants";

const AGENT_NAMES = [
  "Ticket Analysis Agent",
  "Memory Retrieval Agent",
  "Solution Agent",
  "Verification Agent",
  "MEMORA Orchestrator",
];

export default function ActivitiesPage({ selectedTicketId, onClearTicket }) {
  const [activities, setActivities] = useState([]);
  const [agentFilter, setAgentFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [ticketFilter, setTicketFilter] = useState(
    selectedTicketId ? String(selectedTicketId) : ""
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadActivities = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.getActivities({
        agent_name: agentFilter,
        status: statusFilter,
        ticket_id: ticketFilter.trim() || undefined,
        limit: 100,
      });
      setActivities(data);
    } catch (err) {
      setError(err.message || "Unable to load agent activities.");
    } finally {
      setLoading(false);
    }
  }, [agentFilter, statusFilter, ticketFilter]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const data = await api.getActivities({
          agent_name: agentFilter,
          status: statusFilter,
          ticket_id: ticketFilter.trim() || undefined,
          limit: 100,
        });
        if (active) {
          setActivities(data);
          setError("");
        }
      } catch (err) {
        if (active) setError(err.message || "Unable to load agent activities.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [agentFilter, statusFilter, ticketFilter]);

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">EXECUTION TELEMETRY</p>
          <h1>Agent Activity Center</h1>
          <p className="page-subtitle">
            Inspect agent executions, processing durations, verification decisions,
            and error diagnostics recorded in PostgreSQL.
          </p>
        </div>
        <button
          type="button"
          className="secondary-button"
          onClick={loadActivities}
          disabled={loading}
        >
          ↻ Refresh
        </button>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      <section className="content-card">
        <div className="ticket-toolbar">
          <input
            aria-label="Filter by ticket ID"
            className="search-input"
            type="number"
            min="1"
            placeholder="Filter by Ticket ID (optional)..."
            value={ticketFilter}
            onChange={(e) => {
              setTicketFilter(e.target.value);
              if (!e.target.value && onClearTicket) onClearTicket();
            }}
          />
          <select
            aria-label="Filter by agent name"
            className="filter-select"
            value={agentFilter}
            onChange={(e) => setAgentFilter(e.target.value)}
          >
            <option value="all">All agents</option>
            {AGENT_NAMES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by activity status"
            className="filter-select"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">All statuses</option>
            <option value="success">Success</option>
            <option value="warning">Warning</option>
            <option value="error">Error</option>
          </select>
        </div>

        <div className="activity-summary">
          <strong>{activities.length}</strong>
          <span>
            Recorded agent activity event(s)
            {ticketFilter ? ` for Ticket #${ticketFilter}` : ""}
          </span>
        </div>

        {loading ? (
          <div className="empty-state">Loading agent activities...</div>
        ) : activities.length === 0 ? (
          <div className="empty-state">No agent activities match your filters.</div>
        ) : (
          <div className="timeline">
            {activities.map((activity) => (
              <article className="timeline-item" key={activity.id}>
                <span
                  className={`timeline-dot dot-${getActivityColor(
                    activity.action,
                    activity.status
                  )}`}
                />
                <div className="timeline-content">
                  <div className="timeline-heading">
                    <h3>
                      {activity.agent_name}
                      {activity.ticket_id ? ` · Ticket #${activity.ticket_id}` : ""}
                    </h3>
                    <span>
                      {activity.duration_ms != null
                        ? `${activity.duration_ms} ms · `
                        : ""}
                      {activity.created_at
                        ? new Date(activity.created_at).toLocaleString()
                        : "Time unavailable"}
                    </span>
                  </div>
                  <p className="activity-action">
                    {(activity.action || "activity").replaceAll("_", " ")} · Status:{" "}
                    <strong>{activity.status || "success"}</strong>
                  </p>
                  {activity.error_message && (
                    <div className="alert alert-error">
                      Error: {activity.error_message}
                    </div>
                  )}
                  {activity.details?.memory_source && (
                    <p className="activity-action">
                      Memory source: <strong>{
                        activity.details.memory_source === "meko_memory"
                          ? "Meko Memory"
                          : activity.details.memory_source === "meko_shared_knowledge"
                            ? "Meko Shared Knowledge"
                            : activity.details.memory_source === "postgres_fallback"
                              ? "PostgreSQL Fallback"
                              : "No verified memory"
                      }</strong>
                      {activity.details.meko_status
                        ? ` · Meko ${activity.details.meko_status}`
                        : ""}
                    </p>
                  )}
                  <details className="activity-details">
                    <summary>View activity payload</summary>
                    <pre>{JSON.stringify(activity.details, null, 2)}</pre>
                  </details>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </>
  );
}
