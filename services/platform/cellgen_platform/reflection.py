"""ACE's Reflector -> Curator -> deterministic merge, applied to the playbook.

The counting half of the explicit brain (``Knowledge._observe``) was already
ACE-style: every solve is a COUNT delta on a (condition, action) entry. This
module adds the language half, following *Agentic Context Engineering*
(Zhang et al., ICLR 2026):

* **Generator** -- whoever operated the episode. The local agent is shown
  playbook ids (``[pb-0007]``, ``[in-0003]``) in its briefing; the ids found in
  the episode's messages are the bullets it was given.
* **Reflector** -- an LLM reads the trace (actions, objectives, verifier
  verdicts, how it ended) and the bullets that were shown, and returns a
  structured critique plus a helpful / harmful / neutral tag per shown bullet.
  It may refine its own critique for a few rounds (ACE: one round
  under-extracts, too many degrade; default here is 2).
* **Curator** -- an LLM turns the critique into delta operations. Only ``ADD``
  of a new *insight* bullet is allowed: text is never rewritten by a model,
  which is what keeps detail from collapsing over many updates. An ADD that
  names a valid action (``"action": {"name", "params"}``, checked against the
  action registry) becomes a ``pb-`` action entry instead: KNS found that only
  lessons naming a concrete action help, and only those can be replayed
  through the verifier by the precision gate.
* **Merge** -- plain code, no model. ADDs are validated (condition tags must
  come from the known vocabulary), de-duplicated against existing insights
  under the same condition, and appended; tags become counter increments.
* **Grow and refine** -- ``refine`` merges near-duplicate insights and retires
  low-utility ones once the playbook passes a size cap (ACE's lazy mode).

ACE found that without ground-truth labels the context can be polluted by
misleading signals. Here the label is the verifier and the score, and two
guards keep the model's opinion from outrunning them: a bullet tag is counted
only if it agrees with what the solves showed (no "helpful" on an episode that
never verified), and a new insight starts as a ``candidate`` that the agent
sees marked *unproven* until real episodes promote it.
"""

from __future__ import annotations

import json
import re
from collections import Counter

ID_RE = re.compile(r"\[((?:pb|in)-\d{4})\]")
TAGS = ("helpful", "harmful", "neutral")

REFLECTOR_PROMPT = """You are the Reflector of a knowledge base for standard-cell placement and routing.
An operator worked one episode: it changed the CP-SAT model and solved, the independent verifier
checked each layout, and the score is a reference cost (lower is better).

Diagnose the episode. Be concrete: name actions, parameters and objective numbers.
Then tag each playbook bullet the operator was shown: helpful (following it moved toward a better
verified layout), harmful (it misled), or neutral (not used or no effect).

Answer with one JSON object and nothing else:
{{"reasoning": "...", "error_identification": "what went wrong, or 'none'",
  "root_cause": "...", "correct_approach": "...",
  "key_insight": "one reusable lesson: When <condition>, <action>, because <reason>; or 'none'",
  "bullet_tags": [{{"id": "pb-0001", "tag": "helpful"}}]}}

Task: {task}
Outcome: {outcome} ({summary})
State at the end: {state}
Process: {preset}

Steps (action params -> status objective verifier):
{steps}

Bullets shown to the operator:
{bullets}
"""

REFINE_PROMPT = """Here is your previous reflection on the same episode:
{previous}

Make it sharper: is the key insight specific (numbers, actions) and reusable on another cell, or is it
generic advice? Are the bullet tags supported by the steps? Return the improved JSON object in the
same format, or the same object if it cannot be improved.

{original}"""

CURATOR_PROMPT = """You are the Curator of a playbook for standard-cell placement and routing.
Turn the reflection below into delta operations on the playbook. Rules:
* The only operation is ADD of a new insight bullet. Never restate an existing bullet; if the lesson is
  already covered, return no operations.
* "conditions" must be chosen from this vocabulary (the state in which the insight applies):
{vocabulary}
* "content" is one or two sentences, concrete and actionable, at most 300 characters.
* If the lesson is "do this action here", add "action": the exact action and parameters, from this list:
{actions}
  Only a lesson that names a concrete action can be checked by replaying it; it will be shown to
  operators only after replays verify it. Leave "action" out when the lesson names no single action.
* Return at most 2 operations. If the reflection has no reusable lesson, return an empty list.

Answer with one JSON object and nothing else:
{{"reasoning": "...", "operations": [{{"type": "ADD", "conditions": ["size:medium"], "content": "...",
  "action": {{"name": "enable_dummy_slots", "params": {{"count": 2}}}}}}]}}

Reflection:
{reflection}

Existing bullets under related conditions:
{existing}
"""

# Actions a lesson may not name as action memory: they end or reset the episode.
NOT_MEMORABLE = ("finish", "load_cell")


def action_menu(registry: dict) -> str:
    """One line per action a lesson may name: ``name {param: type, ...}`` (no queries, no finish)."""
    lines = []
    for name, adef in registry.items():
        if adef.readonly or name in NOT_MEMORABLE:
            continue
        props = adef.params.model_json_schema().get("properties", {})
        parts = []
        for key, spec in props.items():
            kind = spec.get("type") or "/".join(str(a.get("type")) for a in spec.get("anyOf", []) if a.get("type"))
            parts.append(f"{key}: {kind or 'any'}")
        lines.append(f"  {name} {{{', '.join(parts)}}}")
    return "\n".join(lines)


# ------------------------------------------------------------------ parsing
def parse_json(text: str) -> dict | None:
    """The first JSON object in a model reply; tolerant of fences and <think> blocks."""
    if not text:
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start:i + 1])
                        return obj if isinstance(obj, dict) else None
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


# --------------------------------------------------------------- similarity
def _grams(text: str, n: int = 3) -> Counter:
    t = re.sub(r"\s+", " ", text.lower()).strip()
    return Counter(t[i:i + n] for i in range(max(1, len(t) - n + 1)))


def similarity(a: str, b: str) -> float:
    """Character-trigram cosine. Offline and deterministic, standing in for
    ACE's embedding comparison; an embedding function can be injected instead."""
    ga, gb = _grams(a), _grams(b)
    dot = sum(v * gb.get(k, 0) for k, v in ga.items())
    na = sum(v * v for v in ga.values()) ** 0.5
    nb = sum(v * v for v in gb.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


# ------------------------------------------------------------------- trace
def episode_trace(ep: dict, limit: int = 40) -> str:
    lines = []
    for e in ep["events"]:
        if e["kind"] != "action":
            continue
        r = e.get("result") or {}
        ver = r.get("verifier") or {}
        verdict = "" if not ver else ("verified" if ver.get("pass") else
                                      "verifier FAIL " + ",".join(sorted(k for k, c in (ver.get("checks") or {}).items()
                                                                       if c and c.get("pass") is False)))
        params = json.dumps({k: v for k, v in (e.get("params") or {}).items() if k != "summary"},
                            ensure_ascii=False)[:160]
        lines.append(f"{e['seq']}. {e['action']} {params} -> {r.get('status', '')} "
                     f"{'' if r.get('objective') is None else r['objective']} {verdict}".rstrip())
    if len(lines) > limit:
        lines = lines[:limit // 2] + [f"... {len(lines) - limit} steps omitted ..."] + lines[-limit // 2:]
    return "\n".join(lines) or "(no actions)"


def shown_bullet_ids(messages: list[dict]) -> list[str]:
    """Bullet ids the operator was shown (briefings, tool results) or cited."""
    seen: list[str] = []
    for m in messages:
        for pid in ID_RE.findall(m.get("content") or ""):
            if pid not in seen:
                seen.append(pid)
    return seen


def episode_evidence(ep: dict) -> dict:
    """What the solves showed, independent of any model's opinion."""
    results = [e["result"] for e in ep["events"] if e.get("result") and e["result"].get("status") not in (None, "QUERY")]
    verified = [r for r in results if (r.get("verifier") or {}).get("pass")]
    objs = [r["objective"] for r in verified if r.get("objective") is not None]
    first = next((r["objective"] for r in results if r.get("objective") is not None), None)
    return {"solves": len(results), "verified": bool(verified),
            "improved": bool(objs and first is not None and min(objs) < first - 1e-9),
            "best": min(objs) if objs else None}


def admissible(tag: str, evidence: dict) -> bool:
    """A model's tag counts only where the verifier and the score agree with it."""
    if tag == "helpful":
        return evidence["verified"]
    if tag == "harmful":
        return evidence["solves"] > 0
    return True
