import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { USER_ROLES, isStaffRole } from "../constants";

export default function SettingsPage({ currentUser, onLogout }) {
  const [config, setConfig] = useState(null);
  const [users, setUsers] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [userMessage, setUserMessage] = useState("");

  const [newUser, setNewUser] = useState({
    username: "",
    full_name: "",
    email: "",
    password: "",
    role: "Support Agent",
  });

  const isAdmin = currentUser?.role === "Administrator";
  const isStaff = isStaffRole(currentUser?.role);

  const loadAdminData = useCallback(async () => {
    if (!isStaff) return;
    setLoading(true);
    setError("");
    try {
      if (isStaff) {
        const cfg = await api.getSystemConfig();
        setConfig(cfg);
      }
      if (isAdmin) {
        const [userList, logs] = await Promise.all([
          api.getUsers(),
          api.getAuditLogs(),
        ]);
        setUsers(userList);
        setAuditLogs(logs);
      }
    } catch (err) {
      setError(err.message || "Failed to load administration settings.");
    } finally {
      setLoading(false);
    }
  }, [isAdmin, isStaff]);

  useEffect(() => {
    let active = true;
    (async () => {
      if (!isStaff) return;
      if (active) setLoading(true);
      try {
        if (isStaff) {
          const cfg = await api.getSystemConfig();
          if (active) setConfig(cfg);
        }
        if (isAdmin) {
          const [userList, logs] = await Promise.all([
            api.getUsers(),
            api.getAuditLogs(),
          ]);
          if (active) {
            setUsers(userList);
            setAuditLogs(logs);
          }
        }
      } catch (err) {
        if (active) setError(err.message || "Failed to load administration settings.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [isAdmin, isStaff]);

  const handleCreateUser = async (e) => {
    e.preventDefault();
    setUserMessage("");
    try {
      const created = await api.createUser(newUser);
      setUserMessage(`Created user '${created.username}' with role ${created.role}.`);
      setNewUser({
        username: "",
        full_name: "",
        email: "",
        password: "",
        role: "Support Agent",
      });
      await loadAdminData();
    } catch (err) {
      setUserMessage(`Error: ${err.message}`);
    }
  };

  const handleRoleChange = async (userId, role) => {
    setUserMessage("");
    try {
      await api.updateUser(userId, { role });
      setUserMessage("Updated user role.");
      await loadAdminData();
    } catch (err) {
      setUserMessage(`Error: ${err.message}`);
    }
  };

  const handleToggleActive = async (user) => {
    setUserMessage("");
    try {
      await api.updateUser(user.id, { is_active: !user.is_active });
      setUserMessage(
        `${user.username} ${!user.is_active ? "enabled" : "disabled"}.`
      );
      await loadAdminData();
    } catch (err) {
      setUserMessage(`Error: ${err.message}`);
    }
  };

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">ADMINISTRATION & SECURITY</p>
          <h1>Settings & Administration</h1>
          <p className="page-subtitle">
            Manage your profile, role-based access control, AI model thresholds, and
            security audit records.
          </p>
        </div>
        <div className="row-actions">
          {isStaff && (
            <button
              type="button"
              className="secondary-button"
              onClick={loadAdminData}
              disabled={loading}
            >
              {loading ? "Refreshing..." : "↻ Refresh"}
            </button>
          )}
          <button type="button" className="danger-button" onClick={onLogout}>
            Sign Out
          </button>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {loading && !config && isStaff && (
        <div className="content-card">
          <div className="empty-state">Loading administration settings...</div>
        </div>
      )}

      <section className="content-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">USER PROFILE</p>
            <h2>{currentUser?.full_name}</h2>
          </div>
          <span className="status-badge status-resolved">{currentUser?.role}</span>
        </div>

        <div className="result-meta">
          <div>
            <span>Username</span>
            <strong>@{currentUser?.username}</strong>
          </div>
          <div>
            <span>Email</span>
            <strong>{currentUser?.email}</strong>
          </div>
          <div>
            <span>Account Status</span>
            <strong>{currentUser?.is_active ? "Active" : "Disabled"}</strong>
          </div>
        </div>
      </section>

      {config && (
        <section className="content-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">MODEL & PIPELINE CONFIGURATION</p>
              <h2>Active AI Configuration</h2>
            </div>
            <span
              className={`status-badge ${
                (config.ai_provider?.reachable ?? config.ollama?.reachable)
                  ? "status-resolved"
                  : "status-needs_human_review"
              }`}
            >
              {config.ai_provider?.provider === "openrouter"
                ? `OpenRouter (Free): ${config.ai_provider.reachable ? "Online" : "Offline"}`
                : config.ai_provider?.provider === "none"
                  ? "Cloud AI: Disabled"
                  : `Ollama: ${
                      (config.ai_provider?.reachable ?? config.ollama?.reachable)
                        ? "Online"
                        : "Offline"
                    }`}
            </span>
          </div>

          <div className="result-meta">
            <div>
              <span>Embedding Model</span>
              <strong>
                {config.embeddings_enabled === false
                  ? "Disabled (Lexical Fallback)"
                  : config.embedding_model || "Not configured"}
              </strong>
            </div>
            <div>
              <span>AI Provider</span>
              <strong>
                {config.ai_provider?.provider === "openrouter"
                  ? `OpenRouter Cloud (${config.ai_provider?.free_only ? "Free-Only" : "Standard"})`
                  : config.ai_provider?.provider === "ollama"
                    ? "Ollama (Local/Tunnel)"
                    : "Disabled (Memory & Human Review)"}
              </strong>
            </div>
            <div>
              <span>Generation Model</span>
              <strong>
                {config.generation_model || "None"}{" "}
                {(config.ai_provider?.reachable ?? config.ollama?.reachable)
                  ? (config.ai_provider?.model_available ?? config.ollama?.model_available)
                    ? "(Ready)"
                    : "(Model Missing)"
                  : ""}
              </strong>
            </div>
            <div>
              <span>Retrieval Threshold</span>
              <strong>{config.retrieval_threshold}</strong>
            </div>
            <div>
              <span>Verification Threshold</span>
              <strong>{config.verification_threshold}</strong>
            </div>
            <div>
              <span>Duplicate Threshold</span>
              <strong>{config.duplicate_problem_threshold}</strong>
            </div>
            <div>
              <span>Primary Memory Provider</span>
              <strong>{config.memory_provider?.primary || "Meko"}</strong>
            </div>
            <div>
              <span>Meko Configuration</span>
              <strong>
                {config.memory_provider?.configured
                  ? "Configured; live status on Dashboard"
                  : "Not configured"}
              </strong>
            </div>
            <div>
              <span>Legacy Memory Fallback</span>
              <strong>PostgreSQL CollectiveMemory</strong>
            </div>
          </div>
        </section>
      )}

      {isAdmin && (
        <>
          <section className="content-card">
            <div className="section-heading">
              <div>
                <p className="eyebrow">ACCESS CONTROL</p>
                <h2>User & Role Management</h2>
                <p>
                  Create Support Agents, Reviewers, Administrators, or Regular Users.
                </p>
              </div>
            </div>

            {userMessage && (
              <div
                className={`result-message ${
                  userMessage.startsWith("Error:")
                    ? "result-warning"
                    : "result-success"
                }`}
              >
                {userMessage}
              </div>
            )}

            <form className="ticket-form" onSubmit={handleCreateUser}>
              <div className="two-col-form">
                <div className="form-field">
                  <label htmlFor="new-user-name">Username</label>
                  <input
                    id="new-user-name"
                    value={newUser.username}
                    onChange={(e) =>
                      setNewUser({ ...newUser, username: e.target.value })
                    }
                    required
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="new-user-full">Full Name</label>
                  <input
                    id="new-user-full"
                    value={newUser.full_name}
                    onChange={(e) =>
                      setNewUser({ ...newUser, full_name: e.target.value })
                    }
                    required
                  />
                </div>
              </div>

              <div className="two-col-form">
                <div className="form-field">
                  <label htmlFor="new-user-email">Email</label>
                  <input
                    id="new-user-email"
                    type="email"
                    value={newUser.email}
                    onChange={(e) =>
                      setNewUser({ ...newUser, email: e.target.value })
                    }
                    required
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="new-user-pass">Password (min 8 chars)</label>
                  <input
                    id="new-user-pass"
                    type="password"
                    minLength={8}
                    value={newUser.password}
                    onChange={(e) =>
                      setNewUser({ ...newUser, password: e.target.value })
                    }
                    required
                  />
                </div>
              </div>

              <div className="form-actions">
                <select
                  className="filter-select"
                  value={newUser.role}
                  onChange={(e) =>
                    setNewUser({ ...newUser, role: e.target.value })
                  }
                >
                  {USER_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
                <button type="submit" className="primary-button">
                  + Create User
                </button>
              </div>
            </form>

            <div className="ticket-list admin-user-list">
              {users.map((u) => (
                <div className="ticket-item" key={u.id}>
                  <div className="ticket-main">
                    <div className="ticket-title-row">
                      <h3>
                        {u.full_name} (@{u.username})
                      </h3>
                      <span
                        className={`status-badge ${
                          u.is_active
                            ? "status-resolved"
                            : "status-needs_human_review"
                        }`}
                      >
                        {u.is_active ? "Active" : "Disabled"}
                      </span>
                    </div>
                    <p className="ticket-description">{u.email}</p>
                  </div>
                  <div className="row-actions">
                    <select
                      className="filter-select"
                      value={u.role}
                      disabled={u.id === currentUser?.id}
                      onChange={(e) => handleRoleChange(u.id, e.target.value)}
                    >
                      {USER_ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={u.id === currentUser?.id}
                      onClick={() => handleToggleActive(u)}
                    >
                      {u.is_active ? "Disable" : "Enable"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="content-card">
            <div className="section-heading">
              <div>
                <p className="eyebrow">SECURITY LOGS</p>
                <h2>Administrative Audit Trail</h2>
              </div>
            </div>
            {auditLogs.length === 0 ? (
              <div className="empty-state">No security audit events yet.</div>
            ) : (
              <div className="compact-list">
                {auditLogs.slice(0, 25).map((log) => (
                  <div className="compact-row" key={log.id}>
                    <div>
                      <strong>{log.action}</strong> ({log.username || "anonymous"})
                      <p className="muted-line">
                        Resource: {log.resource || "-"} · Status: {log.status}
                      </p>
                    </div>
                    <span>
                      {log.created_at
                        ? new Date(log.created_at).toLocaleString()
                        : "-"}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </>
  );
}
