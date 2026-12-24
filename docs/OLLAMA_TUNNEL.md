# Laptop Ollama through Tailscale Funnel (controlled test; non-commercial plan)

## Minimum Startup Commands After Computer Restart (PowerShell)
1. Ensure Ollama is running on `127.0.0.1:11434` with `qwen2.5:3b` (`ollama list`; start `ollama serve` if not running). Do not set `OLLAMA_HOST=0.0.0.0`.
2. Start the authenticated local proxy (automatically reads `OLLAMA_AUTH_TOKEN` from environment or `backend/.env.ollama`):
   ```powershell
   .\backend\venv\Scripts\python.exe .\scripts\ollama_proxy.py
   ```
3. Expose only proxy port `8787` via Tailscale Funnel (never port `11434`):
   ```powershell
   tailscale funnel --bg 8787
   tailscale funnel status
   ```
   Verify `https://<machine>.ts.net/api/tags` returns `401` without auth and `200` with `Authorization: Bearer <token>`.

## Render (use a test service or a preview, with a test Neon branch)
    MEMORA_OLLAMA_ENABLED=true
    OLLAMA_URL=https://<name from funnel output>/api/generate
    OLLAMA_MODEL=qwen2.5:3b
    OLLAMA_TIMEOUT=90
    OLLAMA_AUTH_TOKEN=<same token>
    MEMORA_EMBEDDINGS_ENABLED=false  # or true if FastEmbed ONNX model is pre-cached within RAM limits

Render build command (from `backend/`): `pip install -r requirements-render.txt && python download_model.py`
Run one Uvicorn worker. After deploy, `/api/status` should show `"embeddings_ready": true`.
If the model cannot load, the app keeps running with exact-duplicate checks and Meko retrieval, and retries after 5 minutes.

## Test
1. Sign in as staff: Settings/admin config or `/api/status` should show Ollama reachable.
2. Submit a new ticket unlike any stored memory. Expect source `Ollama` and human review needed.
3. Approve it, then submit the identical ticket and check no second memory is created.
4. Stop the proxy, submit another new ticket, and expect manual investigation.
