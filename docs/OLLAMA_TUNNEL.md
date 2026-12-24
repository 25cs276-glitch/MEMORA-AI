# Laptop Ollama through Tailscale Funnel (controlled test; non-commercial plan)

## Laptop
1. `ollama list` must show `qwen2.5:3b`. Keep Ollama on its default 127.0.0.1; do not set `OLLAMA_HOST=0.0.0.0`.
2. Generate a token: `python -c "import secrets; print(secrets.token_urlsafe(48))"`
3. Start the proxy from the repository root.
   PowerShell: `$env:OLLAMA_AUTH_TOKEN="<token>"; python scripts/ollama_proxy.py`
   macOS/Linux: `OLLAMA_AUTH_TOKEN=<token> python3 scripts/ollama_proxy.py`
4. Install Tailscale, sign in, then in a second terminal: `tailscale funnel 8787`
   Approve the Funnel prompt if shown. Funnel port 8787 only, never 11434.
5. Stop with Ctrl+C in both terminals. Keep the laptop awake during the test.

## Render (use a test service or a preview, with a test Neon branch)
    MEMORA_OLLAMA_ENABLED=true
    OLLAMA_URL=https://<name from funnel output>/api/generate
    OLLAMA_MODEL=qwen2.5:3b
    OLLAMA_TIMEOUT=75
    OLLAMA_AUTH_TOKEN=<same token>
    MEMORA_EMBEDDINGS_ENABLED=true

Render build command (from `backend/`): `pip install -r requirements-render.txt && python download_model.py`
Run one Uvicorn worker. After deploy, `/api/status` should show `"embeddings_ready": true`.
If the model cannot load, the app keeps running with exact-duplicate checks and Meko retrieval, and retries after 5 minutes.

## Test
1. Sign in as staff: Settings/admin config or `/api/status` should show Ollama reachable.
2. Submit a new ticket unlike any stored memory. Expect source `Ollama` and human review needed.
3. Approve it, then submit the identical ticket and check no second memory is created.
4. Stop the proxy, submit another new ticket, and expect manual investigation.
