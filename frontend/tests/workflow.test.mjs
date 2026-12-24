import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom" });
after(() => server.close());

async function renderPage(path, props = {}) {
  const { default: Page } = await server.ssrLoadModule(path);
  return renderToStaticMarkup(React.createElement(Page, props));
}

test("ticket intake exposes required fields", async () => {
  const html = await renderPage("/src/pages/SubmitTicketPage.jsx");
  assert.match(html, /Submit Support Ticket/);
  assert.match(html, /id="submit-title"[^>]*required/);
  assert.match(html, /id="submit-description"[^>]*required/);
  assert.match(html, /submit-category/);
});

test("review center renders its review queue", async () => {
  const html = await renderPage("/src/pages/ReviewCenterPage.jsx", { currentUser: { role: "reviewer" } });
  assert.match(html, /Review Center/i);
  assert.match(html, /pending/i);
});

test("memory center renders its search view", async () => {
  const html = await renderPage("/src/pages/MemoriesPage.jsx");
  assert.match(html, /Memory Center/i);
  assert.match(html, /search/i);
});

test("dashboard hides Meko internal cards for Regular User and shows for staff", async () => {
  const userHtml = await renderPage("/src/pages/DashboardPage.jsx", {
    currentUser: { role: "Regular User" },
    stats: { tickets: { total: 1, open: 1, resolved: 0, needs_human_review: 0 } },
  });
  assert.doesNotMatch(userHtml, /Pending Meko Writes/);

  const staffHtml = await renderPage("/src/pages/DashboardPage.jsx", {
    currentUser: { role: "Reviewer" },
    stats: { tickets: { total: 1, open: 1, resolved: 0, needs_human_review: 0 } },
    mekoStatus: { configured: false, queue: { available: false } },
  });
  assert.match(staffHtml, /Pending Meko Writes/);
});

test("tickets, activities, settings, and auth views render cleanly", async () => {
  const ticketsHtml = await renderPage("/src/pages/TicketsPage.jsx", {
    currentUser: { id: 1, role: "Regular User" },
  });
  assert.match(ticketsHtml, /Ticket Management/);

  const activitiesHtml = await renderPage("/src/pages/ActivitiesPage.jsx", {});
  assert.match(activitiesHtml, /Agent Activity Center/);

  const settingsHtml = await renderPage("/src/pages/SettingsPage.jsx", {
    currentUser: { username: "admin", full_name: "Admin", email: "a@b.c", role: "Administrator", is_active: true },
  });
  assert.match(settingsHtml, /User &amp; Role Management/);

  const authHtml = await renderPage("/src/components/AuthView.jsx", {
    needsBootstrap: false,
    sessionNotice: "Your session expired. Please sign in again.",
  });
  assert.match(authHtml, /Your session expired/);
});

test("session expiration triggers unauthorized handler and clears token", async () => {
  const { api, setStoredToken, setUnauthorizedHandler } = await server.ssrLoadModule("/src/api.js");
  const originalFetch = globalThis.fetch;
  const originalStorage = globalThis.localStorage;
  const store = { memora_auth_token: "expired-jwt" };
  globalThis.localStorage = {
    getItem: (k) => store[k] || null,
    setItem: (k, v) => { store[k] = v; },
    removeItem: (k) => { delete store[k]; },
  };
  let expiredCalled = false;
  setUnauthorizedHandler(() => { expiredCalled = true; });
  globalThis.fetch = async () => Response.json({ detail: "Token expired" }, { status: 401 });
  try {
    setStoredToken("expired-jwt");
    await assert.rejects(api.getMe(), /Token expired/);
    assert.equal(expiredCalled, true);
    assert.equal(store.memora_auth_token, undefined);
  } finally {
    setUnauthorizedHandler(null);
    globalThis.fetch = originalFetch;
    globalThis.localStorage = originalStorage;
  }
});
