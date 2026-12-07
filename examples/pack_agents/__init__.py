"""Scripted reference agents for the fixture packs under `packs/`.

One module per domain, each a straight-line script on the adapter kit
(`agent_eval.adapters.InMemoryRun`) that passes its pack and exposes a few
injectable bugs through an environment variable, so the pack has something to
catch. Not LLM agents: they exist to prove the packs are runnable offline and
that each fixture measures what its README says.

    agent-eval run --agent examples.pack_agents.fintech_agent:from_env --suite packs/fintech/suite.yaml
    FINTECH_AGENT_BUG=repeat_transfer agent-eval run --agent examples.pack_agents.fintech_agent:from_env ...
"""
