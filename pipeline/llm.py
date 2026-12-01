"""One way to ask Claude for JSON. Every stage that calls the model goes through here.

- Structured output (output_config.format) so the reply always parses against the schema.
- Adaptive thinking; effort set per call (Opus 5.5 defaults to medium, so it is always explicit).
- The system prompt is cached: it is identical across every segment of a run.
- Server-side refusal fallback. These transcripts are long talks about exploits and breaches,
  which can trip a safety classifier; the fallback re-runs a declined request on a model that
  can take it. If the whole chain still declines, the caller gets None and records that.
"""
from __future__ import annotations
import json
import core

_client = None

def client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(max_retries=6)
    return _client

def call_json(system: str, user: str, schema: dict, effort: str = "high",
              max_tokens: int = 16000) -> tuple[dict | None, object, str]:
    """Returns (parsed JSON or None on refusal, usage, stop_reason)."""
    resp = client().beta.messages.create(
        model=core.MODEL,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        thinking={"type": "adaptive"},
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    )
    if resp.stop_reason == "refusal":
        cat = getattr(resp.stop_details, "category", None) if resp.stop_details else None
        return None, resp.usage, f"refusal:{cat}"
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("model output hit max_tokens; raise the limit for this stage")
    txt = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return json.loads(txt), resp.usage, resp.stop_reason
