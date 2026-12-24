import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { TICKET_CATEGORIES, isReviewerRole, isStaffRole } from "../constants";

export default function MemoriesPage({ currentUser, onInspectTicket }) {
  const [memories, setMemories] = useState([]);
  const [results, setResults] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [verifiedFilter, setVerifiedFilter] = useState("all");

  const [selectedDetail, setSelectedDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [showForm, setShowForm] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState("");
  const [newMemory, setNewMemory] = useState({
    title: "",
    problem_pattern: "",
    category: "General Support",
    solution: "",
    confidence: 80,
    verified: false,
  });

  const canCreate = isStaffRole(currentUser?.role);
  const canVerify = isReviewerRole(currentUser?.role);

  const loadMemories = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = {
        category: categoryFilter,
        ...(canCreate && verifiedFilter !== "all" ? { verified: verifiedFilter === "verified" } : {}),
      };
      const data = await api.getMemories(params);
      setMemories(data);
      setResults(data);
      setSearchMode(false);
    } catch (err) {
      setError(err.message || "Unable to load collective memories.");
    } finally {
      setLoading(false);
    }
  }, [canCreate, categoryFilter, verifiedFilter]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const params = {
          category: categoryFilter,
          ...(canCreate && verifiedFilter !== "all" ? { verified: verifiedFilter === "verified" } : {}),
        };
        const data = await api.getMemories(params);
        if (!active) return;
        setMemories(data);
        setResults(data);
        setSearchMode(false);
      } catch (err) {
        if (active) setError(err.message || "Unable to load collective memories.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [canCreate, categoryFilter, verifiedFilter]);

  const handleSearch = async (e) => {
    e.preventDefault();
    const q = searchQuery.trim();
    if (!q) {
      setResults(memories);
      setSearchMode(false);
      return;
    }

    setLoading(true);
    setError("");
    setSelectedDetail(null);
    try {
      const data = await api.searchMemories(q);
      setResults(data);
      setSearchMode(true);
    } catch (err) {
      setError(err.message || "Memory search failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleToggleDetail = async (memoryId) => {
    if (selectedDetail?.id === memoryId) {
      setSelectedDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      const detail = await api.getMemoryDetail(memoryId);
      setSelectedDetail(detail);
    } catch (err) {
      setError(err.message || "Failed to load memory history.");
    } finally {
      setDetailLoading(false);
    }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setMessage("");
    try {
      const data = await api.createMemory({
        ...newMemory,
        verified: canVerify ? newMemory.verified : false,
      });
      setMessage(`${data.message} (Memory #${data.memory_id})`);
      setNewMemory({
        title: "",
        problem_pattern: "",
        category: "General Support",
        solution: "",
        confidence: 80,
        verified: false,
      });
      setShowForm(false);
      await loadMemories();
    } catch (err) {
      setMessage(`Error: ${err.message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const stats = useMemo(
    () => ({
      total: memories.length,
      verified: memories.filter((m) => m.verified).length,
      embeddings: memories.filter((m) => m.has_embedding).length,
      reuses: memories.reduce((sum, m) => sum + (m.usage_count || 0), 0),
    }),
    [memories]
  );

  return (
    <>
      <header className="topbar">
        <div>
          <p className="eyebrow">KNOWLEDGE MANAGEMENT</p>
          <h1>Collective Memory Center</h1>
          <p className="page-subtitle">
            Search Meko approved memories first, then preserved PostgreSQL fallback
            memories; inspect source tickets and audit solution revisions.
          </p>
        </div>
        {canCreate && (
          <button
            type="button"
            className="primary-button"
            onClick={() => {
              setShowForm((prev) => !prev);
              setMessage("");
            }}
          >
            {showForm ? "Close Form" : "+ Add Memory"}
          </button>
        )}
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {message && (
        <div
          className={`result-message ${
            message.startsWith("Error:") ? "result-warning" : "result-success"
          }`}
        >
          {message}
        </div>
      )}

      <section className="stats-grid memory-stats">
        <div className="stat-card">
          <div className="stat-icon icon-blue">◈</div>
          <p>Total Memories</p>
          <h2>{stats.total}</h2>
          <span>Stored records</span>
        </div>
        <div className="stat-card">
          <div className="stat-icon icon-green">✓</div>
          <p>Verified Memories</p>
          <h2>{stats.verified}</h2>
          <span>Trusted for reuse</span>
        </div>
        <div className="stat-card">
          <div className="stat-icon icon-purple">⌁</div>
          <p>Embeddings Indexed</p>
          <h2>{stats.embeddings}</h2>
          <span>Semantic vectors ready</span>
        </div>
        <div className="stat-card">
          <div className="stat-icon icon-orange">↻</div>
          <p>Total Reuses</p>
          <h2>{stats.reuses}</h2>
          <span>Recommended to tickets</span>
        </div>
      </section>

      {showForm && canCreate && (
        <section className="content-card">
          <div className="section-heading">
            <div>
              <p className="eyebrow">NEW KNOWLEDGE RECORD</p>
              <h2>Create Collective Memory</h2>
            </div>
          </div>

          <form className="ticket-form" onSubmit={handleCreate}>
            <div className="two-col-form">
              <div className="form-field">
                <label htmlFor="mem-title">Problem Title</label>
                <input
                  id="mem-title"
                  value={newMemory.title}
                  onChange={(e) =>
                    setNewMemory({ ...newMemory, title: e.target.value })
                  }
                  required
                />
              </div>
              <div className="form-field">
                <label htmlFor="mem-category">Category</label>
                <select
                  id="mem-category"
                  value={newMemory.category}
                  onChange={(e) =>
                    setNewMemory({ ...newMemory, category: e.target.value })
                  }
                >
                  {TICKET_CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="form-field">
              <label htmlFor="mem-pattern">Problem Pattern</label>
              <textarea
                id="mem-pattern"
                rows={3}
                value={newMemory.problem_pattern}
                onChange={(e) =>
                  setNewMemory({ ...newMemory, problem_pattern: e.target.value })
                }
                required
              />
            </div>

            <div className="form-field">
              <label htmlFor="mem-solution">Verified Solution</label>
              <textarea
                id="mem-solution"
                rows={4}
                value={newMemory.solution}
                onChange={(e) =>
                  setNewMemory({ ...newMemory, solution: e.target.value })
                }
                required
              />
            </div>

            <div className="two-col-form">
              <div className="form-field">
                <label htmlFor="mem-confidence">
                  Confidence: {newMemory.confidence}%
                </label>
                <input
                  id="mem-confidence"
                  type="number"
                  min={0}
                  max={100}
                  value={newMemory.confidence}
                  onChange={(e) =>
                    setNewMemory({
                      ...newMemory,
                      confidence: Number(e.target.value),
                    })
                  }
                  required
                />
              </div>

              {canVerify && (
                <label className="memory-checkbox">
                  <input
                    type="checkbox"
                    checked={newMemory.verified}
                    onChange={(e) =>
                      setNewMemory({ ...newMemory, verified: e.target.checked })
                    }
                  />
                  Mark as Verified (Reviewer/Admin permission)
                </label>
              )}
            </div>

            <div className="form-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => setShowForm(false)}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="primary-button"
                disabled={submitting}
              >
                {submitting ? "Saving..." : "Save Memory"}
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="content-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">SEMANTIC RETRIEVAL</p>
            <h2>Search Collective Knowledge</h2>
          </div>
        </div>

        <form className="memory-search-form" onSubmit={handleSearch}>
          <input
            aria-label="Search collective memories"
            className="search-input"
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Describe a support problem to search verified memories by meaning..."
          />
          {!searchMode && (
            <>
              <select
                aria-label="Filter memories by category"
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
              {canCreate && (
                <select
                  aria-label="Filter memories by verification status"
                  className="filter-select"
                  value={verifiedFilter}
                  onChange={(e) => setVerifiedFilter(e.target.value)}
                >
                  <option value="all">All verification states</option>
                  <option value="verified">Verified only</option>
                  <option value="unverified">Unverified only</option>
                </select>
              )}
            </>
          )}
          <button type="submit" className="primary-button" disabled={loading}>
            {loading ? "Searching..." : "Semantic Search"}
          </button>
          {searchMode && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => {
                setSearchQuery("");
                setResults(memories);
                setSearchMode(false);
              }}
            >
              Clear
            </button>
          )}
        </form>
      </section>

      <section className="content-card">
        <div className="section-heading">
          <div>
            <p className="eyebrow">KNOWLEDGE BASE</p>
            <h2>{searchMode ? "Semantic Search Results" : "All Collective Memories"}</h2>
            <p>{results.length} record(s) shown. Raw embedding vectors are kept private.</p>
          </div>
          <button
            type="button"
            className="secondary-button"
            onClick={loadMemories}
            disabled={loading}
          >
            ↻ Refresh
          </button>
        </div>

        {loading ? (
          <div className="empty-state">Loading memories...</div>
        ) : results.length === 0 ? (
          <div className="empty-state">No collective memories found.</div>
        ) : (
          <div className="memory-list">
            {results.map((memory) => (
              <article className="memory-item" key={memory.id}>
                <div className="memory-item-top">
                  <div className="memory-title-block">
                    <span className="memory-id">
                      MEMORY #{memory.id}
                      {memory.category ? ` · ${memory.category}` : ""}
                    </span>
                    <h3>{memory.title}</h3>
                  </div>
                  <span
                    className={`status-badge ${
                      memory.verified
                        ? "status-resolved"
                        : "status-needs_human_review"
                    }`}
                  >
                    {memory.verified ? "Verified" : "Unverified"}
                  </span>
                </div>

                <p className="memory-problem">{memory.problem_pattern}</p>

                <div className="memory-meta">
                  <span>Confidence: {memory.confidence ?? 0}%</span>
                  <span>
                    Embedding: {memory.has_embedding ? "Available" : "Missing"}
                  </span>
                  <span>Reuses: {memory.usage_count ?? 0}</span>
                  <span>
                    Source: {memory.source === "meko_shared_knowledge"
                      ? "Meko Shared Knowledge"
                      : memory.source === "meko_memory"
                        ? "Meko Memory"
                        : "PostgreSQL Fallback"}
                  </span>
                  {memory.source_ticket_id && (
                    <span>Source Ticket: #{memory.source_ticket_id}</span>
                  )}
                  {memory.similarity_score_kind === "postgres_exact_match" ? (
                    <span>Match: Exact verified match</span>
                  ) : memory.similarity_score_kind === "postgres_text_rank" ? (
                    <span>
                      Lexical Rank:{" "}
                      {memory.text_search_rank != null
                        ? Number(memory.text_search_rank).toFixed(2)
                        : "Matched"}
                    </span>
                  ) : (
                    memory.similarity_score != null && (
                      <span>
                        Similarity: {(Number(memory.similarity_score) * 100).toFixed(1)}%
                      </span>
                    )
                  )}
                </div>

                <div className="row-actions">
                  <button
                    type="button"
                    className="text-button memory-view-button"
                    onClick={() => handleToggleDetail(memory.id)}
                  >
                    {selectedDetail?.id === memory.id
                      ? "Hide Details & History ↑"
                      : "View Solution & Audit History →"}
                  </button>
                  {memory.source_ticket_id && (
                    <button
                      type="button"
                      className="text-button memory-view-button"
                      onClick={() => onInspectTicket(memory.source_ticket_id)}
                    >
                      Inspect Source Ticket #{memory.source_ticket_id}
                    </button>
                  )}
                </div>

                {selectedDetail?.id === memory.id && (
                  <div className="memory-detail">
                    {detailLoading ? (
                      <p>Loading audit history...</p>
                    ) : (
                      <>
                        <h4>Stored Solution</h4>
                        <pre className="solution-pre">
                          {selectedDetail.solution}
                        </pre>

                        <h4>Update & Audit History</h4>
                        {selectedDetail.history?.length > 0 ? (
                          <div className="compact-list">
                            {selectedDetail.history.map((h) => (
                              <div className="compact-row" key={h.id}>
                                <div>
                                  <strong>{h.action}</strong> by{" "}
                                  {h.actor_name || "system"}
                                  <p className="muted-line">{h.notes}</p>
                                </div>
                                <span>
                                  {h.created_at
                                    ? new Date(h.created_at).toLocaleString()
                                    : "-"}
                                </span>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p>No audit revisions recorded yet.</p>
                        )}
                      </>
                    )}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
    </>
  );
}
