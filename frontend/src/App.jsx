import { useCallback, useEffect, useState } from "react";
import { api, getStoredToken, setStoredToken } from "./api";
import AuthView from "./components/AuthView";
import { isReviewerRole } from "./constants";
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

  const loadDashboard = useCallback(async () => {
    setDashboardLoading(true);
    setDashboardError("");
    try {
      const [data, meko] = await Promise.all([
        api.getDashboardStats(),
        api.getMekoStatus().catch(() => null),
      ]);
      setDashboardStats(data);
      setMekoStatus(meko);
    } catch (err) {
      setDashboardError(err.message || "Unable to load dashboard statistics.");
    } finally {
      setDashboardLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const boot = await api.getBootstrapStatus();
        if (!active) return;
        setNeedsBootstrap(Boolean(boot.needs_bootstrap));

        if (getStoredToken()) {
          try {
            const me = await api.getMe();
            if (active) {
              setCurrentUser(me);
            }
          } catch {
            setStoredToken("");
          }
        }
      } catch (err) {
        if (active) {
          setAuthError(err.message || "Cannot reach MEMORA AI backend.");
        }
      } finally {
        if (active) {
          setAuthReady(true);
        }
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!currentUser) return;
    let active = true;
    (async () => {
      setDashboardLoading(true);
      try {
        const [data, meko] = await Promise.all([
          api.getDashboardStats(),
          api.getMekoStatus().catch(() => null),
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
    setNeedsBootstrap(false);
    setCurrentUser(user);
    setActivePage("dashboard");
  };

  const handleLogout = () => {
    setStoredToken("");
    setCurrentUser(null);
    setDashboardStats(null);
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
        </div>
      </div>
    );
  }

  if (!currentUser) {
    return (
      <AuthView
        needsBootstrap={needsBootstrap}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  const pendingCount = dashboardStats?.tickets?.needs_human_review ?? 0;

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

        <nav className="sidebar-nav">
          <button
            type="button"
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
            className={`nav-link ${activePage === "submit" ? "active" : ""}`}
            onClick={() => setActivePage("submit")}
          >
            <span>＋</span> Submit Ticket
          </button>

          <button
            type="button"
            className={`nav-link ${activePage === "tickets" ? "active" : ""}`}
            onClick={() => setActivePage("tickets")}
          >
            <span>▤</span> Ticket Management
          </button>

          <button
            type="button"
            className={`nav-link ${activePage === "review" ? "active" : ""}`}
            onClick={() => setActivePage("review")}
          >
            <span>✓</span> Human Review
            {isReviewerRole(currentUser.role) && pendingCount > 0 && (
              <span className="nav-badge">{pendingCount}</span>
            )}
          </button>

          <button
            type="button"
            className={`nav-link ${activePage === "memories" ? "active" : ""}`}
            onClick={() => setActivePage("memories")}
          >
            <span>◈</span> Memory Center
          </button>

          <button
            type="button"
            className={`nav-link ${activePage === "activities" ? "active" : ""}`}
            onClick={() => setActivePage("activities")}
          >
            <span>◷</span> Agent Activities
          </button>

          <button
            type="button"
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
          <p>
            Meko{" "}
            {mekoStatus?.connection?.connected === true
              ? "connected"
              : mekoStatus?.configured
                ? "configured"
                : "not configured"}
          </p>
        </div>
      </aside>

      <main className="main-content">
        {activePage === "dashboard" && (
          <DashboardPage
            stats={dashboardStats}
            mekoStatus={mekoStatus}
            loading={dashboardLoading}
            error={dashboardError}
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
