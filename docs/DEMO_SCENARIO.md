# MEMORA AI — Demonstration Scenario (College IT Helpdesk)

This scenario demonstrates MEMORA AI's core principle: **Every approved solution becomes reusable intelligence for future problems.**

---

## Actors

1. **Student (`student_maya` — `Regular User`)**
2. **IT Reviewer (`reviewer_sam` — `Reviewer`)**

---

## Step 1: Novel Ticket Submission (No Verified Memory Yet)

1. `student_maya` signs in and navigates to **Submit Ticket**.
2. Submits:
   - **Title:** `Classroom HDMI projector displays No Signal`
   - **Description:** `Connected my Windows laptop to the Room 204 projector via HDMI cable, but the screen stays blank. I already restarted my laptop.`
   - **Category:** `General Support`
3. **Pipeline Execution:**
   - **Ticket Analysis Agent** refines category from `General Support` to `Hardware Issue`, assigns priority `Medium`, and extracts entities (`laptop`, `hdmi`, `projector`, `screen`).
   - **Memory Retrieval Agent** searches verified memories (`threshold = 0.75`) -> no relevant match found.
   - **Solution Agent** extracts `"Restarted the laptop"` as already attempted, prompts local **Ollama (`qwen2.5:3b`)**, validates numbered steps + escalation, and omits repeating a laptop restart.
   - **Verification Agent** sets `verified = False` and `decision = needs_human_review`.
   - Ticket enters `needs_human_review`.

---

## Step 2: Human-in-the-Loop Review & Memory Creation

1. `reviewer_sam` opens **Human Review Center**, selects Maya's ticket from the pending queue, and refines the troubleshooting steps:
   ```text
   1. Press Win + P and select "Duplicate" or "Extend" display mode.
   2. Verify the projector input source is set to the active HDMI port (HDMI 1 / HDMI 2).
   3. Test with the backup HDMI cable stored at the podium.
   4. Escalate to Classroom AV Support (ext. 4400) if no signal persists.
   ```
2. Clicks **Approve & Store Memory**.
3. Backend atomically:
   - Marks the ticket `resolved`
   - Saves the verified `Solution` attributed to `reviewer_sam`
   - Embeds the problem pattern and stores a new `verified = True` `CollectiveMemory` (`confidence = 90`, `source_ticket_id`)
   - Writes an entry to `memory_audits` and `agent_activities`

---

## Step 3: Future Similar Ticket Automatically Reuses Collective Intelligence

1. Later that week, another user submits:
   - **Title:** `Projector in Lecture Hall 3 shows blank screen on HDMI`
   - **Description:** `Plugged laptop into lecture hall HDMI cable and projector says no signal.`
2. **Pipeline Execution:**
   - **Memory Retrieval Agent** matches the newly stored verified memory above `0.78` similarity.
   - **Solution Agent** returns `source = "Collective Memory"` immediately (no Ollama call needed!).
   - **Verification Agent** returns `verified = True` (`recommend_solution`), increments `usage_count`, and logs a `"reused"` entry in `memory_audits`.

---

## Step 4: Inspecting Telemetry & Auditability

- **Dashboard** updates real counts (Resolved Tickets, Verified Memories, Retrieval Hit Rate, Verified Memory Reuses).
- **Memory Center** displays the new memory, `Embedding: Available`, `Source Ticket`, and full **Update & Audit History** without exposing raw embedding vectors.
- **Agent Activity Center** shows per-agent duration (`ms`), status, and decisions.

---

## Step 5: Rejecting an Unsafe or Incorrect Recommendation

1. A user submits a separate novel ticket, such as a lab workstation repeatedly redirecting during campus SSO. Use a unique ticket title and a clearly stated test issue.
2. If no verified memory matches, the Solution Agent calls local Ollama. The Verification Agent marks the result `needs_human_review`; generated text is never auto-approved.
3. A reviewer opens **Human Review Center**, selects the test ticket, and enters a specific reason such as “The suggested change is not approved for managed lab devices.”
4. The reviewer selects **Reject**. The ticket remains `needs_human_review`, review history records the reason, and no collective memory is created from the rejected suggestion.

## Step 6: Updating an Existing Memory During Review

This branch covers the approval-time duplicate update path when a similar verified memory becomes available after initial ticket retrieval—for example, a reviewer records the known resolution while the ticket is already waiting for review.

1. Submit a unique novel test ticket and confirm that initial retrieval finds no suitable verified memory and that generation requires review.
2. Before approval, add or verify a matching test memory with a draft solution. Keep the ticket’s title/problem pattern sufficiently similar to that memory.
3. Reviewer edits the pending solution and approves it.
4. The backend compares the ticket against verified memories using the duplicate threshold (`0.85`). On a safe match it updates the existing memory, attributes the reviewer, updates confidence, and records a `MemoryAudit` with the previous and new solution. The ticket becomes `resolved`.
5. Inspect the memory detail history and ticket activity, then submit a later paraphrase to confirm the revised memory can be retrieved and recommended.

For a repeatable demonstration, use disposable accounts and clearly labeled test records in a non-production database. Do not create or reject records in a production helpdesk merely to rehearse the demo.
