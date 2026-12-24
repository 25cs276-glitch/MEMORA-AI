"""Meko Cloud MCP client.

The client discovers tool schemas on each short-lived Streamable HTTP session,
filters optional arguments to the server's current schema, and never logs tokens
or raw server exceptions. MCP calls are synchronous at this boundary because the
existing FastAPI ticket and review handlers are synchronous.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx


DEFAULT_MCP_URL = "https://mcp.mekodata.ai/mcp"
DEFAULT_DATAPACK_ID = "75508a37-b7c0-49c9-9b4a-64a802e1d3a3"
AGENT_ID = "memora-ai"


def conversation_id_for_source(source_key: str) -> str:
    """Return a stable UUID conversation identifier for an idempotent source."""
    return str(uuid5(NAMESPACE_URL, f"MEMORA-AI:{source_key}"))


def extract_conversation_id(payload: Any) -> str | None:
    """Find a UUID conversation identifier in common MCP response envelopes."""
    if isinstance(payload, dict):
        for key in ("conversation", "data", "result", "structuredContent", "content"):
            conversation_id = extract_conversation_id(payload.get(key))
            if conversation_id:
                return conversation_id
        for key in ("conversation_id", "id"):
            value = payload.get(key)
            if isinstance(value, str):
                try:
                    return str(UUID(value))
                except ValueError:
                    pass
    elif isinstance(payload, list):
        for value in payload:
            conversation_id = extract_conversation_id(value)
            if conversation_id:
                return conversation_id
    return None


def parse_approved_memory_text(text: Any) -> dict[str, str]:
    """Extract MEMORA fields from the controlled text format used by memory_add."""
    value = str(text or "")
    parsed: dict[str, str] = {}
    source_marker = "MEMORA_SOURCE_KEY: "
    if value.startswith(source_marker):
        parsed["source_key"] = value[len(source_marker):].partition("\n")[0].strip()
    for key, label in (("title", "Title:"), ("category", "Category:"),
                       ("problem_pattern", "Problem:")):
        marker = f"\n{label} "
        start = value.find(marker)
        if start >= 0:
            end = value.find("\n", start + len(marker))
            parsed[key] = value[start + len(marker): end if end >= 0 else None].strip()
    marker = "\nApproved solution: "
    start = value.find(marker)
    if start >= 0:
        parsed["solution"] = value[start + len(marker):].strip()
    return parsed


class MekoUnavailable(RuntimeError):
    """Raised when Meko is not configured or cannot complete an MCP call."""


class MekoToolUnavailable(MekoUnavailable):
    """Raised when the live server does not expose a requested tool/schema."""


@dataclass(frozen=True)
class MekoSettings:
    api_key: str
    mcp_url: str = DEFAULT_MCP_URL
    datapack_id: str = DEFAULT_DATAPACK_ID
    enabled: bool = False
    timeout: float = 8.0
    promote_approved_memories: bool = False
    search_knowledge_base: bool = True

    @classmethod
    def from_env(cls) -> "MekoSettings":
        key = os.getenv("MEKO_API_KEY", "").strip()
        requested = os.getenv("MEKO_ENABLED", "false").strip().lower() in {
            "1", "true", "yes", "on"
        }
        try:
            timeout = max(1.0, min(float(os.getenv("MEKO_TIMEOUT", "8")), 60.0))
        except ValueError:
            timeout = 8.0
        return cls(
            api_key=key,
            mcp_url=os.getenv("MEKO_MCP_URL", DEFAULT_MCP_URL).strip() or DEFAULT_MCP_URL,
            datapack_id=os.getenv("MEKO_DATAPACK_ID", DEFAULT_DATAPACK_ID).strip()
            or DEFAULT_DATAPACK_ID,
            enabled=requested and bool(key),
            timeout=timeout,
            promote_approved_memories=os.getenv(
                "MEKO_PROMOTE_APPROVED_MEMORIES", "false"
            ).strip().lower() in {"1", "true", "yes", "on"},
            search_knowledge_base=os.getenv(
                "MEKO_SEARCH_KNOWLEDGE_BASE", "true"
            ).strip().lower() in {"1", "true", "yes", "on"},
        )

    @property
    def configured(self) -> bool:
        return self.enabled and bool(self.api_key and self.datapack_id)

    def public_status(self, *, include_datapack_id: bool = False) -> dict[str, Any]:
        if not self.enabled:
            reason = "disabled" if not os.getenv("MEKO_ENABLED", "false").lower() in {
                "1", "true", "yes", "on"
            } else "missing_api_key"
            payload = {
                "enabled": False,
                "configured": False,
                "connected": False,
                "provider": "Meko",
                "reason": reason,
            }
            if include_datapack_id:
                payload["datapack_id"] = self.datapack_id
            return payload
        payload = {
            "enabled": True,
            "configured": self.configured,
            "connected": None,
            "provider": "Meko",
            "reason": None if self.configured else "missing_api_key",
        }
        if include_datapack_id:
            payload["datapack_id"] = self.datapack_id
        return payload


class MekoMCPClient:
    """Thin, schema-aware wrapper over the official MCP Python SDK."""

    def __init__(self, settings: MekoSettings | None = None):
        self.settings = settings or MekoSettings.from_env()

    async def _call_async(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        if not self.settings.configured:
            raise MekoUnavailable("Meko integration is not configured.")
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client
        except ImportError as exc:
            raise MekoUnavailable("The MCP Python SDK is not installed.") from exc

        try:
            async with httpx.AsyncClient(
                headers={
                    "Authorization": f"Bearer {self.settings.api_key}",
                    "User-Agent": "MEMORA-AI/1.0",
                },
                timeout=httpx.Timeout(self.settings.timeout, read=self.settings.timeout),
            ) as http_client:
                async with streamable_http_client(
                    self.settings.mcp_url,
                    http_client=http_client,
                ) as (read_stream, write_stream, _get_session_id):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        tool = next((item for item in tools.tools if item.name == tool_name), None)
                        if tool is None:
                            raise MekoToolUnavailable(
                                f"Meko server does not expose required tool '{tool_name}'."
                            )
                        schema = tool.inputSchema or {}
                        properties = schema.get("properties", {})
                        required = set(schema.get("required", []))
                        filtered = {key: value for key, value in arguments.items() if key in properties}
                        missing = required.difference(filtered)
                        if missing:
                            raise MekoToolUnavailable(
                                f"Meko tool '{tool_name}' requires unsupported input fields."
                            )
                        result = await session.call_tool(tool_name, filtered)
                        if getattr(result, "isError", False):
                            raise MekoUnavailable(f"Meko tool '{tool_name}' returned an error.")
                        structured = getattr(result, "structuredContent", None)
                        if structured is not None:
                            return structured
                        for block in getattr(result, "content", []) or []:
                            text = getattr(block, "text", None)
                            if text:
                                try:
                                    return json.loads(text)
                                except (TypeError, json.JSONDecodeError):
                                    return {"text": text}
                        return {}
        except MekoUnavailable:
            raise
        except Exception as exc:
            # Avoid propagating exception messages that could contain request headers.
            raise MekoUnavailable(
                f"Meko {tool_name} request failed ({type(exc).__name__})."
            ) from None

    def call(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._call_async(tool_name, arguments))
        raise MekoUnavailable("Synchronous Meko call cannot run inside an active event loop.")

    def discover_tools(self) -> list[dict[str, Any]]:
        """Return the live tool names and input schemas for operator verification."""
        if not self.settings.configured:
            raise MekoUnavailable("Meko integration is not configured.")

        async def discover():
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            async with httpx.AsyncClient(
                headers={
                    "Authorization": f"Bearer {self.settings.api_key}",
                    "User-Agent": "MEMORA-AI/1.0",
                },
                timeout=httpx.Timeout(self.settings.timeout, read=self.settings.timeout),
            ) as http_client:
                async with streamable_http_client(
                    self.settings.mcp_url,
                    http_client=http_client,
                ) as (read_stream, write_stream, _get_session_id):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        response = await session.list_tools()
                        return [
                            {"name": tool.name, "description": tool.description,
                             "input_schema": tool.inputSchema}
                        for tool in response.tools
                    ]

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            try:
                return asyncio.run(discover())
            except Exception as exc:
                raise MekoUnavailable(
                    f"Meko tool discovery failed ({type(exc).__name__})."
                ) from None
        raise MekoUnavailable("Synchronous Meko discovery cannot run inside an active event loop.")

    def context_search(
        self,
        query: str,
        *,
        limit: int = 5,
        conversation_id: str | None = None,
    ) -> Any:
        return self.call("context_search", {
            "query": query,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": conversation_id or str(uuid4()),
            "limit": limit,
            "force_source": "auto",
        })

    def knowledgebase_search(
        self,
        query: str,
        *,
        limit: int = 3,
        conversation_id: str | None = None,
    ) -> Any:
        return self.call("knowledgebase_search", {
            "query": query,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": conversation_id or str(uuid4()),
            "limit": limit,
        })

    def memory_search(
        self,
        query: str,
        *,
        limit: int = 10,
        conversation_id: str | None = None,
    ) -> Any:
        return self.call("memory_search", {
            "query": query,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": conversation_id or str(uuid4()),
            "limit": limit,
        })

    def memory_get_by_id(self, memory_id: str) -> Any:
        return self.call("memory_get_by_id", {
            "memory_id": memory_id,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": str(uuid4()),
        })

    def memory_add(
        self,
        text: str,
        *,
        conversation_id: str,
        source_key: str,
        ticket_id: int,
        local_memory_id: int,
        category: str | None,
    ) -> Any:
        return self.call("memory_add", {
            "text": text,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": conversation_id,
            "run_id": source_key,
            "metadata": json.dumps({
                "source": "MEMORA-AI",
                "source_key": source_key,
                "source_ticket_id": ticket_id,
                "local_memory_id": local_memory_id,
                "category": category,
                "memora_verified": True,
                "review_status": "approved",
            }, separators=(",", ":")),
        })

    def memory_update(
        self,
        memory_id: str,
        text: str,
        *,
        conversation_id: str,
    ) -> Any:
        return self.call("memory_update", {
            "memory_id": memory_id,
            "text": text,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": conversation_id,
        })

    def promote(self, memory_ids: list[str]) -> Any:
        return self.call("memory_promote", {
            "memory_ids": memory_ids,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "conversation_id": str(uuid4()),
        })

    def create_conversation(
        self,
        session_id: str,
        title: str,
        *,
        metadata: dict[str, Any] | None = None,
        agent_id: str = AGENT_ID,
    ) -> Any:
        return self.call("conversation_create", {
            "session_id": session_id,
            "title": title,
            "datapack_id": self.settings.datapack_id,
            "agent_id": agent_id,
            "metadata": json.dumps(metadata or {}, separators=(",", ":")),
        })

    def add_conversation_message(self, conversation_id: str, *, ticket_id: int,
                                 input_text: str, output_text: str, seed: str) -> Any:
        return self.call("conversation_add_message", {
            "conversation_id": conversation_id,
            "input": input_text,
            "output": output_text,
            "datapack_id": self.settings.datapack_id,
            "agent_id": AGENT_ID,
            "seed": seed,
            "metadata": json.dumps(
                {"source": "MEMORA-AI", "ticket_id": ticket_id},
                separators=(",", ":"),
            ),
        })


def extract_search_hits(payload: Any, source: str) -> list[dict[str, Any]]:
    """Normalize common MCP JSON result shapes without trusting conversations."""
    if not isinstance(payload, dict) or payload.get("error") or payload.get("detail"):
        return []
    bucket_names = {
        "memory": ("memory", "memories"),
        "knowledge_base": ("knowledge_base", "knowledgebase", "knowledge_base_results"),
    }.get(source, (source, "results", "matches"))
    values: Any = None
    for key in bucket_names:
        if key in payload:
            values = payload[key]
            break
    if isinstance(values, dict):
        nested_bucket = next(
            (values[key] for key in bucket_names if key in values),
            None,
        )
        values = nested_bucket if nested_bucket is not None else values.get(
            "results", values.get("matches", [])
        )
    if not isinstance(values, list):
        values = payload.get("results", payload.get("matches", []))
    if isinstance(values, dict):
        nested_bucket = next(
            (values[key] for key in bucket_names if key in values),
            None,
        )
        values = nested_bucket if nested_bucket is not None else values.get(
            "results", values.get("matches", [])
        )
    if not isinstance(values, list):
        return []
    output = []
    for item in values:
        if not isinstance(item, dict):
            continue
        metadata_value = item.get("metadata")
        if isinstance(metadata_value, dict):
            metadata = metadata_value
        elif isinstance(metadata_value, str):
            try:
                parsed_metadata = json.loads(metadata_value)
            except json.JSONDecodeError:
                parsed_metadata = {}
            metadata = parsed_metadata if isinstance(parsed_metadata, dict) else {}
        else:
            metadata = {}
        text = (
            item.get("text")
            or item.get("content")
            or item.get("document")
            or item.get("memory")
            or item.get("data")
            or ""
        )
        parsed = parse_approved_memory_text(text)
        solution = item.get("solution") or metadata.get("solution") or parsed.get("solution")
        title = item.get("title") or metadata.get("title") or parsed.get("title") or "Meko result"
        # Only MEMORA's own approval metadata authorizes automatic reuse.
        # A generic Meko `verified` flag is not proof of MEMORA human review.
        verified = bool(
            metadata.get("source") == "MEMORA-AI"
            and metadata.get("memora_verified") is True
            and metadata.get("review_status") == "approved"
        )
        if source == "memory" and (solution or text or metadata.get("source_key")):
            cosine = item.get(
                "raw_similarity_score",
                item.get("similarity_score", item.get("similarity")),
            )
            output.append({
                "id": str(item.get("id") or metadata.get("source_key") or ""),
                "remote_ids": [item[key] for key in ("id", "memory_id")
                               if key in item and item[key] is not None],
                "source_marker": parsed.get("source_key"),
                "title": str(title),
                "problem_pattern": str(item.get("problem_pattern") or metadata.get("problem_pattern") or parsed.get("problem_pattern") or ""),
                "solution": str(solution or text),
                # Meko's `score` is a composite rank and is not cosine
                # similarity. Only use an explicitly raw/similarity field for
                # MEMORA's calibrated threshold.
                "score": cosine,
                "rank_score": item.get("score"),
                "score_kind": "cosine" if cosine is not None else "meko_rank",
                "verified": verified,
                "shared": bool(
                    item.get("shared") is True
                    or item.get("promoted") is True
                    or metadata.get("shared") is True
                    or metadata.get("promoted") is True
                    or metadata.get("visibility") == "shared"
                ),
                "metadata": metadata,
                "source_key": metadata.get("source_key") or parsed.get("source_key"),
                "source": "meko_memory",
            })
        elif source == "knowledge_base" and text:
            output.append({"title": str(title), "text": str(text), "score": item.get("score"),
                           "source": "meko_knowledge_base", "metadata": metadata})
    return output
