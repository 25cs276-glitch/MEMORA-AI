const API_BASE =
  import.meta.env.VITE_API_BASE_URL?.trim() || "http://127.0.0.1:8000";

const TOKEN_KEY = "memora_auth_token";

export function getStoredToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setStoredToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

async function request(path, options = {}) {
  const token = getStoredToken();
  const headers = {
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };

  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  let data = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await response.json();
  }

  if (!response.ok) {
    if (response.status === 401 && token) {
      setStoredToken("");
    }
    const err = new Error(data?.detail || `Request failed (${response.status})`);
    err.status = response.status;
    throw err;
  }

  return data;
}

export const api = {
  getBaseUrl: () => API_BASE,
  getHealth: () => request("/health"),
  getBootstrapStatus: () => request("/api/auth/bootstrap-status"),
  bootstrapAdmin: (payload) =>
    request("/api/auth/bootstrap", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  register: (payload) =>
    request("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  login: (payload) =>
    request("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getMe: () => request("/api/auth/me"),

  getDashboardStats: () => request("/api/dashboard/stats"),
  getMekoStatus: () => request("/api/integrations/meko/status"),

  createTicket: (payload) =>
    request("/api/tickets", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getTickets: (params = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "" && v !== "all") {
        query.set(k, String(v));
      }
    });
    const qs = query.toString();
    return request(`/api/tickets${qs ? `?${qs}` : ""}`);
  },
  getTicketDetail: (ticketId) => request(`/api/tickets/${ticketId}`),
  updateTicket: (ticketId, payload) =>
    request(`/api/tickets/${ticketId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  getTicketActivities: (ticketId) =>
    request(`/api/tickets/${ticketId}/activities`),

  submitFeedback: (ticketId, payload) =>
    request(`/api/tickets/${ticketId}/feedback`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getPendingReviews: () => request("/api/reviews/pending"),
  getReviewHistory: () => request("/api/reviews/history"),

  getMemories: (params = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "" && v !== "all") {
        query.set(k, String(v));
      }
    });
    const qs = query.toString();
    return request(`/api/memories${qs ? `?${qs}` : ""}`);
  },
  searchMemories: (q) =>
    request(`/api/memories/search?q=${encodeURIComponent(q)}`),
  getMemoryDetail: (memoryId) => request(`/api/memories/${memoryId}`),
  createMemory: (payload) =>
    request("/api/memories", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getActivities: (params = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "" && v !== "all") {
        query.set(k, String(v));
      }
    });
    const qs = query.toString();
    return request(`/api/activities${qs ? `?${qs}` : ""}`);
  },

  getSystemConfig: () => request("/api/admin/config"),
  getUsers: () => request("/api/admin/users"),
  createUser: (payload) =>
    request("/api/admin/users", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateUser: (userId, payload) =>
    request(`/api/admin/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  getAuditLogs: () => request("/api/admin/audit-logs"),
};
