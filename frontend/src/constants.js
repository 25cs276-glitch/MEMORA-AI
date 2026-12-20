export const TICKET_CATEGORIES = [
  "Account Access",
  "Hardware Issue",
  "Network Issue",
  "Software Issue",
  "Website Performance",
  "General Support",
];

export const TICKET_PRIORITIES = ["Low", "Medium", "High", "Critical"];

export const USER_ROLES = [
  "Administrator",
  "Reviewer",
  "Support Agent",
  "Regular User",
];

export function getStatusLabel(status) {
  if (status === "resolved") return "Resolved";
  if (status === "needs_human_review") return "Needs Review";
  if (status === "open") return "Open";
  if (status === "closed") return "Closed";
  return status || "Unknown";
}

export function getActivityColor(action, status) {
  if (status === "error" || action === "solution_rejected") return "red";
  if (status === "warning" || action === "human_review_required") return "orange";
  if (action === "solution_verified" || action === "solution_accepted") return "green";
  if (action === "solution_generated") return "blue";
  if (action === "ticket_processing_completed") return "purple";
  return "gray";
}

export function isStaffRole(role) {
  return ["Administrator", "Reviewer", "Support Agent"].includes(role);
}

export function isReviewerRole(role) {
  return ["Administrator", "Reviewer"].includes(role);
}

export function getMemorySourceLabel(source) {
  const labels = {
    meko_memory: "Meko Memory",
    meko_shared_knowledge: "Meko Shared Knowledge",
    postgres_fallback: "PostgreSQL Fallback",
    newly_generated: "Newly generated",
  };
  return Object.hasOwn(labels, source) ? labels[source] : "Unknown source";
}
