import time


class MEMORAOrchestrator:
    """Coordinates specialized MEMORA AI support pipeline modules sequentially."""

    def __init__(
        self,
        ticket_analysis_agent,
        memory_retrieval_agent,
        solution_agent,
        verification_agent,
    ):
        self.ticket_analysis_agent = ticket_analysis_agent
        self.memory_retrieval_agent = memory_retrieval_agent
        self.solution_agent = solution_agent
        self.verification_agent = verification_agent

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
                "error_message": str(exc),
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
            self.memory_retrieval_agent.retrieve_memory,
            **retrieval_kwargs,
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
            "matched_memory_id": matched_memory.id if matched_memory else None,
            "matched_memory_title": matched_memory.title if matched_memory else None,
            "similarity_score": similarity_score,
            "reason": retrieval_result.get("reason"),
            "candidates_evaluated": retrieval_result.get("candidates_evaluated"),
        }
        agent_runs.append({**retrieval_meta, "details": retrieval_details})

        # STEP 3: Generate or retrieve solution
        solution_result, solution_meta = self._run_stage(
            "Solution Agent",
            "solution_generated",
            self.solution_agent.generate_solution,
            title=title,
            description=description,
            category=analysis_result["category"],
            retrieved_memory=matched_memory,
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
            "matched_memory_id": matched_memory.id if matched_memory else None,
            "matched_memory_title": matched_memory.title if matched_memory else None,
            "similarity_score": similarity_score,
            "solution_details": solution_result,
            "suggested_solution": solution_result["solution"],
            "solution_source": solution_result["source"],
            "generation_method": solution_result.get("generation_method"),
            "verification": verification_result,
            "agent_runs": agent_runs,
            "total_duration_ms": total_duration_ms,
            "pipeline_status": "partial_error" if pipeline_has_errors else "completed",
        }
