import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const server = await createServer({ server: { middlewareMode: true }, appType: "custom" });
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
