import { getActivityColor, getStatusLabel, isStaffRole } from "../constants";

function DistributionBars({ title, subtitle, data }) {
  const entries = Object.entries(data || {}).sort((a, b) => b[1] - a[1]);
  const maxVal = Math.max(1, ...entries.map(([, val]) => val));

  return (
    <div className="content-card">
      <div className="section-heading compact-heading">
        <div>
          <p className="eyebrow">ANALYTICS</p>
          <h2>{title}</h2>
          <p>{subtitle}</p>
        </div>
      </div>

      {entries.length === 0 ? (
        <div className="empty-state">No records available yet.</div>
      ) : (
        <div className="distribution-list">
          {entries.map(([label, count]) => (
            <div className="distribution-row" key={label}>
              <div className="distribution-labels">
                <span>{label}</span>
                <strong>{count}</strong>
              </div>
              <div className="distribution-track">
                <div
                  className="distribution-fill"
                  style={{ width: `${Math.round((count / maxVal) * 100)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function DashboardPage({
  currentUser,
  stats,
  mekoStatus,
  loading,
  error,
  onRefresh,
  onNavigate,
  onInspectTicket,
}) {
  const isStaff = isStaffRole(currentUser?.role);
  const tickets = stats?.tickets || {};
  const memories = stats?.memories || {};
  const retrieval = stats?.retrieval || {};
  const distributions = stats?.distributions || {};
  const recentTickets = stats?.recent_tickets || [];
  const recentActivities = stats?.recent_activities || [];

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">WORKSPACE / OVERVIEW</p>
          <h1>Dashboard</h1>
          <p className="page-subtitle">
            Real-time ticket metrics, collective memory reuse, and agent telemetry.
          </p>
        </div>
        <div className="topbar-actions row-actions">
          {onRefresh && (
            <button
              type="button"
              className="secondary-button"
              onClick={onRefresh}
              disabled={loading}
            >
              {loading ? "Refreshing..." : "↻ Refresh"}
            </button>
          )}
          <button
            type="button"
            className="primary-button"
            onClick={() => onNavigate("submit")}
          >
            + Submit Ticket
          </button>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      {loading && !stats ? (
        <div className="content-card">
          <div className="empty-state">Loading dashboard metrics...</div>
        </div>
      ) : (
        <>
          <section className="stats-grid">
            <div className="stat-card">
              <div className="stat-icon icon-blue">▤</div>
              <p>Total Tickets</p>
              <h2>{tickets.total ?? 0}</h2>
              <span>Database records</span>
            </div>
            <div className="stat-card">
              <div className="stat-icon icon-orange">◷</div>
              <p>Open Tickets</p>
              <h2>{tickets.open ?? 0}</h2>
              <span>Recommended / active</span>
            </div>
            <div className="stat-card">
              <div className="stat-icon icon-green">✓</div>
              <p>Resolved Tickets</p>
              <h2>{tickets.resolved ?? 0}</h2>
              <span>Completed support cases</span>
            </div>
            <div className="stat-card">
              <div className="stat-icon icon-purple">♧</div>
              <p>Pending Human Reviews</p>
              <h2>{tickets.needs_human_review ?? 0}</h2>
              <span>Awaiting reviewer decision</span>
            </div>
          </section>

          {isStaff && (
            <>
              <section className="stats-grid" aria-label="Meko memory integration">
                <div className="stat-card">
                  <p>Primary Memory Provider</p>
                  <h2>Meko</h2>
                  <span>
                    {mekoStatus?.connection?.discoverable === true
                      ? "Connected"
                      : mekoStatus?.configured
                        ? "Configured; connection not confirmed"
                        : "Not configured"}
                  </span>
                </div>
                <div className="stat-card">
                  <p>Meko Memory Reuse</p>
                  <h2>{retrieval.meko_hits ?? 0}</h2>
                  <span>Approved Meko memories reused</span>
                </div>
                <div className="stat-card">
                  <p>PostgreSQL Fallback</p>
                  <h2>{retrieval.postgres_fallback_hits ?? 0}</h2>
                  <span>Legacy verified memory matches</span>
                </div>
                <div className="stat-card">
                  <p>Pending Meko Writes</p>
                  <h2>{mekoStatus?.queue?.available ? mekoStatus.queue.pending + mekoStatus.queue.retry : "—"}</h2>
                  <span>
                    {mekoStatus?.queue?.available
                      ? `${mekoStatus.queue.failed} failed · ${mekoStatus.queue.shared} shared`
                      : "Outbox migration required or unavailable"}
                  </span>
                </div>
                <div className="stat-card">
                  <p>First-time Tickets</p>
                  <h2>{retrieval.first_time_tickets ?? 0}</h2>
                  <span>No verified Meko or legacy-memory reuse</span>
                </div>
                <div className="stat-card">
                  <p>Repeat Tickets</p>
                  <h2>{retrieval.repeat_tickets ?? 0}</h2>
                  <span>Meko memory, shared knowledge or legacy fallback reused</span>
                </div>
              </section>
              {mekoStatus?.connection?.error && (
                <div className="alert alert-error" role="status">
                  Meko connection check failed: {mekoStatus.connection.error}
                </div>
              )}
            </>
          )}

          <section className="stats-grid">
            <div className="stat-card">
              <p>Verified Memories</p>
              <h2>{memories.verified ?? 0}</h2>
              <span>Of {memories.total ?? 0} total memories</span>
            </div>
            <div className="stat-card">
              <p>Memories With Embeddings</p>
              <h2>{memories.with_embeddings ?? 0}</h2>
              <span>Indexed for semantic search</span>
            </div>
            <div className="stat-card">
              <p>Retrieval Hit Rate</p>
              <h2>{retrieval.hit_rate_percent ?? 0}%</h2>
              <span>
                {retrieval.hits ?? 0} hits / {retrieval.total_searches ?? 0} searches
              </span>
            </div>
            <div className="stat-card">
              <p>Verified Memory Reuses</p>
              <h2>{memories.total_reuses ?? 0}</h2>
              <span>Tracked solution reuses</span>
            </div>
          </section>

          <section className="two-col-grid">
            <DistributionBars
              title="Category Distribution"
              subtitle="Tickets grouped by classified category."
              data={distributions.categories}
            />
            <DistributionBars
              title="Status & Priority Breakdown"
              subtitle="Current ticket workflow distribution."
              data={{
                ...Object.fromEntries(
                  Object.entries(distributions.statuses || {}).map(([k, v]) => [
                    `Status: ${getStatusLabel(k)}`,
                    v,
                  ])
                ),
                ...Object.fromEntries(
                  Object.entries(distributions.priorities || {}).map(([k, v]) => [
                    `Priority: ${k}`,
                    v,
                  ])
                ),
              }}
            />
          </section>

          <section className="two-col-grid">
            <div className="content-card">
              <div className="section-heading compact-heading">
                <div>
                  <p className="eyebrow">LATEST INTAKE</p>
                  <h2>Recent Tickets</h2>
                </div>
                <button
                  type="button"
                  className="text-button"
                  onClick={() => onNavigate("tickets")}
                >
                  View All →
                </button>
              </div>
              {recentTickets.length === 0 ? (
                <div className="empty-state">No tickets recorded yet.</div>
              ) : (
                <div className="compact-list">
                  {recentTickets.map((t) => (
                    <div className="compact-row" key={t.id}>
                      <div>
                        <strong>
                          #{t.id} {t.title}
                        </strong>
                        <p className="muted-line">
                          {t.category} · Priority: {t.priority}
                        </p>
                      </div>
                      <div className="compact-row-right">
                        <span className={`status-badge status-${t.status}`}>
                          {getStatusLabel(t.status)}
                        </span>
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => onInspectTicket(t.id)}
                        >
                          Inspect
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="content-card">
              <div className="section-heading compact-heading">
                <div>
                  <p className="eyebrow">PIPELINE TELEMETRY</p>
                  <h2>Recent Agent Activities</h2>
                </div>
                <button
                  type="button"
                  className="text-button"
                  onClick={() => onNavigate("activities")}
                >
                  Open Feed →
                </button>
              </div>
              {recentActivities.length === 0 ? (
                <div className="empty-state">No agent activities recorded yet.</div>
              ) : (
                <div className="compact-list">
                  {recentActivities.map((act) => (
                    <div className="compact-row" key={act.id}>
                      <div>
                        <strong>{act.agent_name}</strong>
                        <p className="muted-line">
                          Ticket #{act.ticket_id ?? "-"} ·{" "}
                          {(act.action || "").replaceAll("_", " ")}
                          {act.duration_ms != null ? ` (${act.duration_ms} ms)` : ""}
                        </p>
                      </div>
                      <span
                        className={`dot-pill dot-${getActivityColor(
                          act.action,
                          act.status
                        )}`}
                      >
                        {act.status || "success"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </>
      )}
    </>
  );
}
