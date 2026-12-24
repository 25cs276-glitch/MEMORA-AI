import { useCallback, useEffect, useState } from "react";
import { api, getStoredToken, setStoredToken, setUnauthorizedHandler } from "./api";
import AuthView from "./components/AuthView";
import { isReviewerRole, isStaffRole } from "./constants";
import ActivitiesPage from "./pages/ActivitiesPage";
import DashboardPage from "./pages/DashboardPage";
import MemoriesPage from "./pages/MemoriesPage";
import ReviewCenterPage from "./pages/ReviewCenterPage";
import SettingsPage from "./pages/SettingsPage";
import SubmitTicketPage from "./pages/SubmitTicketPage";
import TicketsPage from "./pages/TicketsPage";
import "./App.css";

function App() {
  const [authReady, setAuthReady] = useState(false);
  const [needsBootstrap, setNeedsBootstrap] = useState(false);
  const [currentUser, setCurrentUser] = useState(null);
  const [authError, setAuthError] = useState("");

  const [activePage, setActivePage] = useState("dashboard");
  const [dashboardStats, setDashboardStats] = useState(null);
  const [dashboardLoading, setDashboardLoading] = useState(false);
  const [dashboardError, setDashboardError] = useState("");
  const [mekoStatus, setMekoStatus] = useState(null);

  const [inspectTicketId, setInspectTicketId] = useState(null);
  const [activityTicketId, setActivityTicketId] = useState(null);
  const [sessionNotice, setSessionNotice] = useState("");

  const runAuthBootstrap = useCallback(async (isActive = () => true) => {
    try {
      const boot = await api.getBootstrapStatus();
      if (!isActive()) return;
      setNeedsBootstrap(Boolean(boot.needs_bootstrap));

      if (getStoredToken()) {
        try {
          const me = await api.getMe();
          if (isActive()) {
            setCurrentUser(me);
          }
        } catch {
          setStoredToken("");
        }
      }
      if (isActive()) {
        setAuthError("");
      }
    } catch (err) {
      if (isActive()) {
        setAuthError(err.message || "Cannot reach MEMORA AI backend.");
      }
    } finally {
      if (isActive()) {
        setAuthReady(true);
      }
    }
  }, []);

  const handleRetryAuth = () => {
    setAuthReady(false);
    setAuthError("");
    runAuthBootstrap();
  };

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setCurrentUser(null);
      setDashboardStats(null);
      setMekoStatus(null);
      setActivePage("dashboard");
      setSessionNotice("Your session expired. Please sign in again.");
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  const loadDashboard = useCallback(async (userOverride = null) => {
    const targetUser = userOverride || currentUser;
    setDashboardLoading(true);
    setDashboardError("");
    try {
      const [data, meko] = await Promise.all([
        api.getDashboardStats(),
        isStaffRole(targetUser?.role)
          ? api.getMekoStatus().catch(() => null)
          : Promise.resolve(null),
      ]);
      setDashboardStats(data);
      setMekoStatus(meko);
    } catch (err) {
      setDashboardError(err.message || "Unable to load dashboard statistics.");
    } finally {
      setDashboardLoading(false);
    }
  }, [currentUser]);

  useEffect(() => {
    let active = true;
    (async () => {
      await runAuthBootstrap(() => active);
    })();
    return () => {
      active = false;
    };
  }, [runAuthBootstrap]);

  useEffect(() => {
    if (!currentUser) return;
    let active = true;
    (async () => {
      setDashboardLoading(true);
      try {
        const [data, meko] = await Promise.all([
          api.getDashboardStats(),
          isStaffRole(currentUser.role)
            ? api.getMekoStatus().catch(() => null)
            : Promise.resolve(null),
        ]);
        if (active) {
          setDashboardStats(data);
          setMekoStatus(meko);
          setDashboardError("");
        }
      } catch (err) {
        if (active) {
          setDashboardError(err.message || "Unable to load dashboard stats.");
        }
      } finally {
        if (active) {
          setDashboardLoading(false);
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [currentUser]);

  const handleAuthenticated = (user) => {
    setSessionNotice("");
    setNeedsBootstrap(false);
    setCurrentUser(user);
    setActivePage("dashboard");
  };

  const handleLogout = () => {
    setStoredToken("");
    setSessionNotice("");
    setCurrentUser(null);
    setDashboardStats(null);
    setMekoStatus(null);
    setActivePage("dashboard");
  };

  const handleInspectTicket = (ticketId) => {
    setInspectTicketId(ticketId);
    setActivePage("tickets");
  };

  const handleInspectActivities = (ticketId) => {
    setActivityTicketId(ticketId);
    setActivePage("activities");
  };

  if (!authReady) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <div className="empty-state">Connecting to MEMORA AI...</div>
        </div>
      </div>
    );
  }

  if (authError && !currentUser) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <div className="alert alert-error">{authError}</div>
          <p className="auth-footnote">
            Ensure the FastAPI backend is running at {api.getBaseUrl()}.
          </p>
          <button
            type="button"
            className="primary-button auth-submit"
            onClick={handleRetryAuth}
          >
            Retry Connection
          </button>
        </div>
      </div>
    );
  }

  if (!currentUser) {
    return (
      <AuthView
        needsBootstrap={needsBootstrap}
        sessionNotice={sessionNotice}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const pendingCount = dashboardStats?.tickets?.needs_human_review ?? 0;
  const userIsStaff = isStaffRole(currentUser.role);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">M</div>
          <div>
            <h2>MEMORA AI</h2>
            <span>Collective Support</span>
          </div>
        </div>

        <div className="sidebar-label">WORKSPACE</div>

        <nav className="sidebar-nav" aria-label="Main navigation">
          <button
            type="button"
            aria-current={activePage === "dashboard" ? "page" : undefined}
            className={`nav-link ${activePage === "dashboard" ? "active" : ""}`}
            onClick={() => {
              setActivePage("dashboard");
              loadDashboard();
            }}
          >
            <span>▦</span> Dashboard
          </button>

          <button
            type="button"
            aria-current={activePage === "submit" ? "page" : undefined}
            className={`nav-link ${activePage === "submit" ? "active" : ""}`}
            onClick={() => setActivePage("submit")}
          >
            <span>＋</span> Submit Ticket
          </button>

          <button
            type="button"
            aria-current={activePage === "tickets" ? "page" : undefined}
            className={`nav-link ${activePage === "tickets" ? "active" : ""}`}
            onClick={() => setActivePage("tickets")}
          >
            <span>▤</span> Ticket Management
          </button>

          {userIsStaff && (
            <button
              type="button"
              aria-current={activePage === "review" ? "page" : undefined}
              className={`nav-link ${activePage === "review" ? "active" : ""}`}
              onClick={() => setActivePage("review")}
            >
              <span>✓</span> Human Review
              {isReviewerRole(currentUser.role) && pendingCount > 0 && (
                <span className="nav-badge">{pendingCount}</span>
              )}
            </button>
          )}

          <button
            type="button"
            aria-current={activePage === "memories" ? "page" : undefined}
            className={`nav-link ${activePage === "memories" ? "active" : ""}`}
            onClick={() => setActivePage("memories")}
          >
            <span>◈</span> Memory Center
          </button>

          <button
            type="button"
            aria-current={activePage === "activities" ? "page" : undefined}
            className={`nav-link ${activePage === "activities" ? "active" : ""}`}
            onClick={() => setActivePage("activities")}
          >
            <span>◷</span> Agent Activities
          </button>

          <button
            type="button"
            aria-current={activePage === "settings" ? "page" : undefined}
            className={`nav-link ${activePage === "settings" ? "active" : ""}`}
            onClick={() => setActivePage("settings")}
          >
            <span>⚙</span> Settings & Admin
          </button>
        </nav>

        <div className="sidebar-bottom">
          <div className="online-indicator">
            <span className="online-dot" />
            {currentUser.username}
          </div>
          <p>{currentUser.role}</p>
          <p>
            API {api.getBaseUrl().replace("http://", "").replace("https://", "")}
          </p>
          {userIsStaff && (
            <p>
              Meko{" "}
              {mekoStatus?.connection?.discoverable === true
                ? "connected"
                : mekoStatus?.configured
                  ? "configured"
                  : "not configured"}
            </p>
          )}
        </div>
      </aside>

      <main className="main-content">
        {activePage === "dashboard" && (
          <DashboardPage
            currentUser={currentUser}
            stats={dashboardStats}
            mekoStatus={mekoStatus}
            loading={dashboardLoading}
            error={dashboardError}
            onRefresh={() => loadDashboard()}
            onNavigate={setActivePage}
            onInspectTicket={handleInspectTicket}
          />
        )}

        {activePage === "submit" && (
          <SubmitTicketPage
            currentUser={currentUser}
            onTicketCreated={loadDashboard}
            onNavigate={setActivePage}
            onInspectActivities={handleInspectActivities}
          />
        )}

        {activePage === "tickets" && (
          <TicketsPage
            currentUser={currentUser}
            initialTicketId={inspectTicketId}
            onInspectActivities={handleInspectActivities}
            onTicketsChanged={loadDashboard}
          />
        )}

        {activePage === "review" && (
          <ReviewCenterPage
            currentUser={currentUser}
            onReviewCompleted={loadDashboard}
            onInspectActivities={handleInspectActivities}
          />
        )}

        {activePage === "memories" && (
          <MemoriesPage
            currentUser={currentUser}
            onInspectTicket={handleInspectTicket}
          />
        )}

        {activePage === "activities" && (
          <ActivitiesPage
            key={activityTicketId ?? "all"}
            selectedTicketId={activityTicketId}
            onClearTicket={() => setActivityTicketId(null)}
          />
        )}

        {activePage === "settings" && (
          <SettingsPage currentUser={currentUser} onLogout={handleLogout} />
        )}

        <footer className="footer">
          <strong>MEMORA AI</strong>
          <span>Collective Intelligence for AI Support</span>
        </footer>
      </main>
    </div>
  );
}

export default App;
