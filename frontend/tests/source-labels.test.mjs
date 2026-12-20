import { test } from "node:test";
import assert from "node:assert/strict";
import { getMemorySourceLabel } from "../src/constants.js";

test("Meko and PostgreSQL results have distinct labels", () => {
  assert.equal(getMemorySourceLabel("meko_memory"), "Meko Memory");
  assert.equal(getMemorySourceLabel("postgres_fallback"), "PostgreSQL Fallback");
  assert.equal(getMemorySourceLabel("meko_shared_knowledge"), "Meko Shared Knowledge");
});

test("unknown sources are never presented as generated or Meko", () => {
  assert.equal(getMemorySourceLabel(undefined), "Unknown source");
  assert.equal(getMemorySourceLabel("unrecognized"), "Unknown source");
  assert.equal(getMemorySourceLabel("newly_generated"), "Newly generated");
});
