import time
import logging
from types import SimpleNamespace
from uuid import uuid4

from integrations.meko_client import MekoMCPClient, MekoUnavailable, extract_search_hits
from privacy import redact_sensitive_text

logger = logging.getLogger(__name__)

class MEMORAOrchestrator:
    """Coordinates specialized MEMORA AI support pipeline modules sequentially."""

    def __init__(
        self,
        ticket_analysis_agent,
        memory_retrieval_agent,
        solution_agent,
        verification_agent,
        meko_client=None,
        meko_memory_threshold: float = 0.75,
    ):
        self.ticket_analysis_agent = ticket_analysis_agent
        self.memory_retrieval_agent = memory_retrieval_agent
        self.solution_agent = solution_agent
        self.verification_agent = verification_agent
        self.meko_client = meko_client or MekoMCPClient()
        self.meko_memory_threshold = meko_memory_threshold

    def _retrieve_primary_then_fallback(self, ticket_text, db, category, meko_query=None):
        """Search Meko first and use verified PostgreSQL memories as fallback."""
        meko_state, meko_error = "disabled", None
        context_hits, knowledge_hits = [], []
        timings = {}

        def timed(name, fn, *args, **kwargs):
            start = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                timings[name] = round((time.perf_counter() - start) * 1000, 2)
                logger.info('Memory retrieval %s took %.2f ms', name, timings[name])

        raw_search_text = meko_query or ticket_text
        search_text = redact_sensitive_text(raw_search_text) or raw_search_text
        conversation_id = str(uuid4())
        if self.meko_client.settings.configured:
            try:
                context = timed('meko_context_search', self.meko_client.context_search,
                    search_text,
                    conversation_id=conversation_id,
                )
                meko_state = "available"
                context_hits = extract_search_hits(context, "memory")
            except MekoUnavailable as exc:
                meko_state, meko_error = "unavailable", str(exc)

        category_norm = (category or "").strip().casefold()
        def first_approved(hits):
            """Reuse the first MEMORA-approved hit Meko already ranked as relevant.

            Cosine similarity is a safety gate when Meko supplies
            `raw_similarity_score`. A verified MEMORA memory without cosine is
            still reusable because it already passed human review; the missing
            numeric score is recorded, not invented.
            """
            for hit in hits:
                metadata = hit.get("metadata") or {}
                hit_category = str(metadata.get("category") or "").strip().casefold()
                if not (hit.get("verified") is True and isinstance(hit.get('solution'), str)
                        and hit['solution'].strip()):
                    continue
                if category_norm and hit_category and hit_category != category_norm:
                    continue
                cosine = None
                try:
                    if hit.get("score") is not None:
                        cosine = float(hit.get("score"))
                except (TypeError, ValueError):
                    cosine = None
                if cosine is not None and cosine < self.meko_memory_threshold:
                    continue
                return hit, cosine
            return None, None

        selected, cosine = first_approved(context_hits)
        if selected is None and meko_state == "available":
            # context_search can omit a source bucket or surface only unrelated
            # context. Search the memory source directly, including promoted
            # memories, before concluding that PostgreSQL fallback is needed.
            try:
                direct = timed('meko_memory_search', self.meko_client.memory_search,
                    search_text,
                    conversation_id=conversation_id,
                )
                direct_hits = extract_search_hits(direct, "memory")
                context_hits.extend(direct_hits)
                selected, cosine = first_approved(direct_hits)
            except MekoUnavailable as exc:
                meko_error = f"Memory search failed ({type(exc).__name__})."

        # Knowledge context is only needed when no approved memory supplies the solution.
        if selected is None and meko_state == 'available' and self.meko_client.settings.search_knowledge_base:
            try:
                kb = timed('meko_knowledgebase_search', self.meko_client.knowledgebase_search,
                           search_text, conversation_id=conversation_id)
                knowledge_hits = extract_search_hits(kb, 'knowledge_base')
            except MekoUnavailable as exc:
                meko_error = f'Knowledge base search failed ({type(exc).__name__}).'

        if selected is not None:
            # Keep Meko's returned relevance ordering; raw similarity is only
            # a safety threshold and does not replace Meko's composite ranking.
            hit = selected
            score = cosine
            memory = SimpleNamespace(
                id=str(hit.get("id") or "meko-memory"),
                title=hit.get("title") or "Approved Meko memory",
                problem_pattern=hit.get("problem_pattern") or "",
                category=(hit.get("metadata") or {}).get("category") or category,
                solution=hit["solution"],
                verified=True,
                memory_source=(
                    "meko_shared_knowledge" if hit.get("shared")
                    else "meko_memory"
                ),
            )
            source = memory.memory_source
            return {
                "memory": memory, "similarity_score": score, "memory_found": True,
                "reason": (
                    "Approved Meko memory retrieved."
                    if score is not None
                    else "Approved Meko memory retrieved; Meko did not supply cosine similarity."
                ),
                "candidates_evaluated": len(context_hits),
                "memory_source": source, "meko_status": meko_state,
                "meko_error": meko_error, "knowledge_base_hits": len(knowledge_hits),
                "knowledge_context": [item.get("text", "") for item in knowledge_hits[:3]],
                "local_fallback_used": False,
                "similarity_score_kind": "cosine" if score is not None else "meko_ranked_verified",
                "retrieval_timings_ms": timings,
            }

        result = timed('postgres_fallback', self.memory_retrieval_agent.retrieve_memory,
            ticket_text=ticket_text, db=db, category=category
        )
        text_search = getattr(self.memory_retrieval_agent, 'retrieve_text_memory', None)
        if (not result.get('memory')
                and not result.get('conflict_detected')
                and result.get('similarity_score_kind') not in {'postgres_text_rank', 'postgres_exact_match'}
                and callable(text_search)):
            result = timed('postgres_text_fallback', text_search,
                           ticket_text=ticket_text, db=db, category=category)
        if result.get('memory') and 'similarity_score_kind' not in result:
            result['similarity_score_kind'] = 'cosine'
        result.update({
            "memory_source": "postgres_fallback" if result.get("memory") else "none",
            "meko_status": meko_state, "meko_error": meko_error,
            "knowledge_base_hits": len(knowledge_hits),
            "knowledge_context": [hit.get("text", "") for hit in knowledge_hits[:3]],
            "local_fallback_used": True,
            "retrieval_timings_ms": timings,
        })
        return result

    def _run_stage(self, agent_name: str, action: str, fn, *args, **kwargs):
        """Execute one pipeline stage with timing and structured error capture."""
        start = time.perf_counter()
        try:
            result = fn(*args, **kwargs)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            return result, {
                "agent_name": agent_name,
                "action": action,
                "status": "success",
                "duration_ms": duration_ms,
                "error_message": None,
            }
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            return None, {
                "agent_name": agent_name,
                "action": f"{action}_failed",
                "status": "error",
                "duration_ms": duration_ms,
                "error_message": type(exc).__name__,
            }

    def process_ticket(
        self,
        title: str,
        description: str,
        category: str,
        db,
        priority: str | None = None,
    ):
        """Run the full 4-stage pipeline: analysis -> retrieval -> solution -> verification."""
        pipeline_start = time.perf_counter()
        agent_runs = []

        # STEP 1: Analyze ticket
        analysis_result, analysis_meta = self._run_stage(
            "Ticket Analysis Agent",
            "ticket_analyzed",
            self.ticket_analysis_agent.analyze_ticket,
            title=title,
            description=description,
            provided_category=category,
        )
        if analysis_result is None:
            fallback_cat = (category or "").strip() or "General Support"
            analysis_result = {
                "category": fallback_cat,
                "provided_category": category,
                "detected_category": fallback_cat,
                "category_corrected": False,
                "category_correction_reason": (
                    f"Ticket analysis failed ({analysis_meta['error_message']}); "
                    "preserved provided category."
                ),
                "category_scores": {},
                "priority": priority or "Medium",
                "keywords": [],
                "entities": [],
                "symptoms": [],
                "analyzed": False,
                "error": analysis_meta["error_message"],
            }
        elif priority and priority in {"Low", "Medium", "High", "Critical"}:
            # Preserve explicit high/critical user priority if higher or if agent defaulted
            analysis_result.setdefault("detected_priority", analysis_result.get("priority"))
            analysis_result["user_priority"] = priority
        agent_runs.append({**analysis_meta, "details": analysis_result})

        # STEP 2: Retrieve collective memory
        ticket_text = f"{title}. {description}"
        retrieval_kwargs = {"ticket_text": ticket_text, "db": db}
        # Pass category hint only if the retrieval agent accepts it
        try:
            import inspect as _inspect

            if "category" in _inspect.signature(self.memory_retrieval_agent.retrieve_memory).parameters:
                retrieval_kwargs["category"] = analysis_result.get("category")
        except (TypeError, ValueError):
            pass

        retrieval_result, retrieval_meta = self._run_stage(
            "Memory Retrieval Agent",
            "memory_retrieval_completed",
            self._retrieve_primary_then_fallback,
            ticket_text=ticket_text,
            db=db,
            category=analysis_result.get("category"),
            meko_query=(
                f"Title: {title}\n"
                f"Category: {analysis_result.get('category') or category}\n"
                f"Problem: {description}"
            ),
        )
        if retrieval_result is None:
            retrieval_result = {
                "memory": None,
                "similarity_score": 0.0,
                "memory_found": False,
                "reason": f"Memory retrieval failed: {retrieval_meta['error_message']}",
            }

        matched_memory = retrieval_result.get("memory")
        similarity_score = retrieval_result.get("similarity_score", 0.0)
        retrieval_details = {
            "memory_found": matched_memory is not None,
            "matched_memory_id": matched_memory.id if matched_memory and isinstance(matched_memory.id, int) else None,
            "meko_memory_id": matched_memory.id if matched_memory and getattr(matched_memory, "memory_source", None) in {"meko_memory", "meko_shared_knowledge"} else None,
            "matched_memory_title": matched_memory.title if matched_memory else None,
            "similarity_score": similarity_score,
            "reason": retrieval_result.get("reason"),
            "candidates_evaluated": retrieval_result.get("candidates_evaluated"),
            "memory_source": retrieval_result.get("memory_source", "postgres_fallback" if matched_memory else "none"),
            "meko_status": retrieval_result.get("meko_status", "disabled"),
            "meko_error": retrieval_result.get("meko_error"),
            "knowledge_base_hits": retrieval_result.get("knowledge_base_hits", 0),
            "local_fallback_used": retrieval_result.get("local_fallback_used", True),
            "similarity_score_kind": retrieval_result.get("similarity_score_kind"),
            "text_search_rank": retrieval_result.get("text_search_rank"),
            "conflict_detected": bool(retrieval_result.get("conflict_detected", False)),
            "conflicting_memory_ids": retrieval_result.get("conflicting_memory_ids", []),
            "retrieval_timings_ms": retrieval_result.get("retrieval_timings_ms", {}),
        }
        agent_runs.append({**retrieval_meta, "details": retrieval_details})

        # STEP 3: Generate or retrieve solution
        solution_kwargs = {
            "title": title,
            "description": description,
            "category": analysis_result["category"],
            "retrieved_memory": matched_memory,
        }
        try:
            import inspect as _inspect
            if "knowledge_context" in _inspect.signature(self.solution_agent.generate_solution).parameters:
                solution_kwargs["knowledge_context"] = retrieval_result.get("knowledge_context") or []
        except (TypeError, ValueError):
            pass
        solution_result, solution_meta = self._run_stage(
            "Solution Agent",
            "solution_generated",
            self.solution_agent.generate_solution,
            **solution_kwargs,
        )
        if solution_result is None:
            solution_result = {
                "solution": (
                    "Solution generation encountered an internal error. "
                    "A human support specialist must investigate this ticket."
                ),
                "source": "Human Investigation",
                "memory_used": False,
                "requires_investigation": True,
                "generated": False,
                "generation_method": "error_fallback",
                "error": solution_meta["error_message"],
            }
        elif solution_result.get("generation_method") in ("fallback", "validation_failed"):
            solution_meta["status"] = "warning"
        if retrieval_result.get('similarity_score_kind') == 'postgres_text_rank' and matched_memory:
            solution_result['requires_investigation'] = True
        if retrieval_result.get('similarity_score_kind') == 'postgres_exact_match' and matched_memory:
            solution_result['exact_match'] = True
            solution_result['requires_investigation'] = False
        agent_runs.append({**solution_meta, "details": solution_result})

        # STEP 4: Verify solution
        verification_result, verification_meta = self._run_stage(
            "Verification Agent",
            "solution_verified",
            self.verification_agent.verify_solution,
            solution_result=solution_result,
            similarity_score=similarity_score,
        )
        if verification_result is None:
            verification_result = {
                "verified": False,
                "confidence": 0,
                "similarity_score": round(float(similarity_score or 0.0) * 100, 2),
                "decision": "needs_human_review",
                "reason": (
                    f"Verification failed ({verification_meta['error_message']}). "
                    "Human review is required."
                ),
            }
        elif not verification_result.get("verified"):
            verification_meta["action"] = "human_review_required"
        agent_runs.append({**verification_meta, "details": verification_result})

        total_duration_ms = round((time.perf_counter() - pipeline_start) * 1000, 2)
        pipeline_has_errors = any(run["status"] == "error" for run in agent_runs)

        # STEP 5: Return unified result
        return {
            "ticket_analysis": analysis_result,
            "memory_found": matched_memory is not None,
            "matched_memory_id": matched_memory.id if matched_memory and isinstance(matched_memory.id, int) else None,
            "meko_memory_id": matched_memory.id if matched_memory and getattr(matched_memory, "memory_source", None) in {"meko_memory", "meko_shared_knowledge"} else None,
            "matched_memory_title": matched_memory.title if matched_memory else None,
            "memory_source": retrieval_result.get("memory_source", "postgres_fallback" if matched_memory else "none"),
            "meko_status": retrieval_result.get("meko_status", "disabled"),
            "knowledge_base_hits": retrieval_result.get("knowledge_base_hits", 0),
            "local_fallback_used": retrieval_result.get("local_fallback_used", True),
            "similarity_score": similarity_score,
            "similarity_score_kind": retrieval_result.get('similarity_score_kind'),
            "text_search_rank": retrieval_result.get('text_search_rank'),
            "solution_details": solution_result,
            "suggested_solution": solution_result["solution"],
            "solution_source": solution_result["source"],
            "generation_method": solution_result.get("generation_method"),
            "verification": verification_result,
            "agent_runs": agent_runs,
            "total_duration_ms": total_duration_ms,
            "pipeline_status": "partial_error" if pipeline_has_errors else "completed",
        }
