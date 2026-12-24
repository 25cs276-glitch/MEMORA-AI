import { useState } from "react";
import { api, setStoredToken } from "../api";

export default function AuthView({ needsBootstrap, sessionNotice = "", onAuthenticated }) {
  const [mode, setMode] = useState(needsBootstrap ? "bootstrap" : "login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setError("");

    try {
      let result;
      if (mode === "bootstrap") {
        result = await api.bootstrapAdmin({
          username,
          email,
          full_name: fullName,
          password,
        });
      } else if (mode === "register") {
        result = await api.register({
          username,
          email,
          full_name: fullName,
          password,
        });
      } else {
        result = await api.login({ username, password });
      }

      setStoredToken(result.access_token);
      onAuthenticated(result.user);
    } catch (err) {
      setError(err.message || "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <div className="brand-mark">M</div>
          <div>
            <h1>MEMORA AI</h1>
            <p>Collective Intelligence for AI Support</p>
          </div>
        </div>

        {needsBootstrap ? (
          <div className="result-message result-warning auth-banner">
            <strong>Initial Setup Required:</strong> Create the first
            Administrator account to initialize workspace access control.
          </div>
        ) : (
          <div className="auth-tabs">
            <button
              type="button"
              className={`auth-tab ${mode === "login" ? "active" : ""}`}
              onClick={() => {
                setMode("login");
                setError("");
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              className={`auth-tab ${mode === "register" ? "active" : ""}`}
              onClick={() => {
                setMode("register");
                setError("");
              }}
            >
              Register User
            </button>
          </div>
        )}

        {sessionNotice && <div className="result-message result-warning auth-banner">{sessionNotice}</div>}
        {error && <div className="alert alert-error">{error}</div>}

        <form className="ticket-form" onSubmit={handleSubmit}>
          <div className="form-field">
            <label htmlFor="auth-username">
              {mode === "login" ? "Username or Email" : "Username"}
            </label>
            <input
              id="auth-username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={
                mode === "login" ? "Enter username or email" : "e.g. alex_it"
              }
              required
            />
          </div>

          {(mode === "register" || mode === "bootstrap") && (
            <>
              <div className="form-field">
                <label htmlFor="auth-fullname">Full Name</label>
                <input
                  id="auth-fullname"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="e.g. Alex Johnson"
                  required
                />
              </div>

              <div className="form-field">
                <label htmlFor="auth-email">Email Address</label>
                <input
                  id="auth-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@organization.edu"
                  required
                />
              </div>
            </>
          )}

          <div className="form-field">
            <label htmlFor="auth-password">Password</label>
            <input
              id="auth-password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={
                mode === "login"
                  ? "Enter password"
                  : "Minimum 8 characters"
              }
              minLength={mode === "login" ? 1 : 8}
              required
            />
          </div>

          <button
            className="primary-button auth-submit"
            type="submit"
            disabled={submitting}
          >
            {submitting
              ? "Please wait..."
              : mode === "bootstrap"
              ? "Create Administrator Account"
              : mode === "register"
              ? "Create Account"
              : "Sign In to MEMORA AI"}
          </button>
        </form>

        <p className="auth-footnote">
          Role-based access control protects ticket reviews and verified
          collective memory updates.
        </p>
      </div>
    </div>
  );
}
