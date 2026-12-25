# MEMORA AI — Hackathon Submission Checklist & Demo Guide

**Project Name:** MEMORA AI (Web Application)  
**Hackathon Track:** Never Solve It Twice — Agentic Support  
**Team:** Thangaraj E, Thanusri A  
**GitHub Repository:** https://github.com/25cs276-glitch/MEMORA-AI (`memora-final-consolidation`)  
**Production Frontend URL:** https://memora-ai-ten.vercel.app  
**Production Backend URL:** https://memora-ai-backend-jkg3.onrender.com  

## 1. Deployment Architecture Summary

MEMORA AI is a production web application backed by a multi-agent FastAPI service:
- **Frontend (Vercel):** React + Vite single-page web application (`frontend/`), communicating exclusively with the Render backend via HTTPS REST + JWT (`VITE_API_BASE_URL`).
- **Backend (Render):** FastAPI + SQLAlchemy API (`backend/`) orchestrating Ticket Analysis, Memory Retrieval, Solution Generation, and Verification agents.
- **Database (Neon PostgreSQL):** System of record for `users`, `tickets`, `solutions`, `collective_memories`, `memory_audits`, `agent_activities`, `security_audit_logs`, and `meko_memory_outbox`.
- **Primary AI Memory (Meko MCP):** Verified approved solutions queued transactionally via `MekoMemoryOutbox` with PII/credential redaction (`backend/privacy.py`) before external transmission.
- **Semantic & Lexical Retrieval:** FastEmbed ONNX (`sentence-transformers/all-MiniLM-L6-v2`, 384-d) when enabled + strict PostgreSQL lexical & exact-match fallback.
- **Zero-Cost Cloud AI (OpenRouter Free Models):** Laptop-independent cloud generation (`google/gemma-4-26b-a4b-it:free` with `$0` `openrouter/free` fallback, `MEMORA_ALLOW_PAID_AI=false`) with PII redaction (`backend/privacy.py`) before external prompt transmission and graceful `Human Investigation` fallback on free-tier quota or rate limits. Optional local `Ollama (qwen2.5:3b)` remains available for local development.

## 2. Demo Recording Flow (Live Website)

1. **System Readiness & Dashboard:** Show https://memora-ai-ten.vercel.app loading cleanly and displaying live backend/database/Meko status.
2. **Customer Ticket Intake (First-Time Problem):** Sign in as a `Regular User`, submit a novel IT support issue, and show Ticket Analysis, Memory Retrieval miss, Ollama `qwen2.5:3b` draft generation (or safe human-review routing), and `Needs Review` state.
3. **Human-in-the-Loop Review & Privacy Safeguard:** Sign in as `Reviewer` / `Administrator` in **Human Review**, show rejection/edit validation (including PII blocking), and approve a clean solution to persist it into `CollectiveMemory` and queue Meko outbox delivery.
4. **Never Solve It Twice (Repeat Ticket Reuse):** Submit a matching/similar ticket as a second customer (`Regular User`) and show immediate verified solution reuse, audit trail, and masked ticket title/description protection (customer privacy isolation).
5. **Agent Activity & Auditability:** Show **Agent Activities**, **Memory Center**, and **Settings & Admin** role boundaries.

## 3. Pre-Submission Checklist

- [x] Final consolidated code pushed to GitHub (`memora-final-consolidation`).
- [x] Clean `.env.example` and zero secrets/tokens committed in Git.
- [x] Backend Cloud AI (OpenRouter), privacy, Meko, FastEmbed, and Ollama unit/integration checks verified.
- [x] Frontend `oxlint`, unit tests, and production `vite build` verified.
- [x] Render backend and Vercel frontend deployed on `memora-final-consolidation`.
- [x] Neon PostgreSQL live health and customer data isolation verified.
- [ ] Configure `OPENROUTER_API_KEY` on Render, deploy final commit, verify laptop-independent cloud generation in production, and build final clean source archive on `C:\`.
