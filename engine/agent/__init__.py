"""AGENT - the single UI + AI-development pillar of Dispatch Engine.

AGENT merges what used to be two pillars, UGEN (the UI engine) and UGEN AI
(the built-in developer), into ONE. The change (decision D17) is that AGENT
holds NO model: the Qwen adapter, the model adapters and the model-calling
pipeline were removed from the software. What AGENT keeps is everything an
EXTERNAL AI needs to build a UI or a plugin for a business and still
stay inside the D rules:

    agents.py   the seven-agent standard (D14) + agent_prompt + the rules
    brief       agent_brief() - one self-contained hand-off per request
    guarantee.py  the mechanical D-bar a plugin must pass (verify_box)

The engine's own memory lives beside it in engine/knowledge/ (D15): the
schema, endpoints, plugin contracts, tests, design tokens and the locked
decisions, rebuilt from source. agent_brief() reads that memory, assembles
every agent's locked prompt around it, and states the guarantee - so a
capable AI, outside this software, is told exactly what to build and how to
stay within the rules. What it produces is still checked by guarantee.verify_box
before it may touch a product, which is why an external AI is safe to use.
"""
from .. import knowledge
from .agents import AGENTS, ORDER, RULES, STAGES, agent_prompt
from .guarantee import FORBIDDEN, target_root, verify_box

__all__ = ["AGENTS", "ORDER", "STAGES", "RULES", "agent_prompt",
           "agent_brief", "FORBIDDEN", "target_root", "verify_box"]


def agent_brief(root, task, limit=8):
    """Assemble ONE self-contained hand-off an external AI can act on.

    Nothing here calls a model. agent_brief reads the Engine Knowledge System
    (D15), retrieves the slice the task needs, wraps every agent's locked
    system prompt around it, and states the mechanical guarantee the result
    must pass. The external AI works the agents in order using these
    prompts, writes a plugin, then calls guarantee.verify_box on it; a plugin that
    fails is deleted and the request refused, exactly like hand-written code.

    brief = {stages, rules, context_pack, agents:[agent_prompt x7],
             guarantee:{checks, refusal}}
    """
    index = knowledge.build_index(root)
    pack = knowledge.context_pack(index, task, limit=limit)
    return {
        "stages": list(STAGES),
        "rules": RULES,
        "context_pack": pack,
        "agents": [agent_prompt(role, pack, task) for role in ORDER],
        "guarantee": {
            "verify": "engine.agent.verify_box(box_dir, root, product, scope)",
            "checks": [
                "flat .json/.py only; manifest id == folder name",
                "forbidden-pattern scan (D9): " + ", ".join(FORBIDDEN),
                "PLUGEN contract check -> install on a throw-away instance "
                "-> clean removal",
                "scope: global -> plugins/, product -> products/<name>/plugins/",
            ],
            "refusal": "A plugin that fails any check is deleted and the request "
                       "refused in plain English - nothing half-built stays.",
        },
    }
