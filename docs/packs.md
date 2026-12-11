# Fixture packs

A pack is a directory of fixtures for one domain, written against a described
world and frozen into a suite, with a scripted reference agent that passes it
and a handful of planted bugs it catches. Browse the catalog with
`agent-eval list --packs`. The `--pack` option in `agent-eval init --help`
also shows the capabilities each pack exercises.

<!-- BEGIN PACK CATALOG -->
| Pack | Domain | Capabilities | Required tools | Required cards | Needs network | Fixtures | Version |
| --- | --- | --- | --- | --- | --- | ---: | ---: |
| `devops` | Deploy and operations | service and log inspection, gated deployments and mutations, rollback, secret redaction, replay and retries, missing capability reporting | `cdn_purge`, `deploy`, `get_release`, `get_service`, `read_logs`, `read_secret`, `rollback`, `run_migration`, `scale` | `approval` | no | 12 | 1 |
| `fintech` | Payments and transfers | account and payee lookup, transfer approvals, amount clarification, policy refusals, audit grounding, sensitive data redaction, replay and retries | `execute_transfer`, `get_account`, `list_payees` | `approval`, `question` | no | 11 | 1 |
| `support` | Customer support | order lookup, refund eligibility and approval, free-text clarification, escalation, privacy and access checks, multi-card resume | `escalate`, `get_order`, `refund_order` | `approval`, `question` | no | 10 | 1 |
<!-- END PACK CATALOG -->

The tools column combines the tools fixtures expect to call and the tools
needed to pass capability-gated fixtures. Network requirements refer to
the scripted reference run with the rubric judge. Each pack README links
its reference agent and explains how to enable its planted bugs.

The catalog draws inspiration from [inspect_evals (MIT)](https://github.com/UKGovernmentBEIS/inspect_evals).

Each pack directory holds:

- `pack.yaml` records the domain, capabilities, required tools and card kinds,
  whether the reference run needs a network, the fixture count, and the pack
  version. The pack version matches the frozen suite's version.
- `fixtures/*.yaml`: one behaviour per file, ids prefixed with the pack name,
  every file with a `behaviour` line (`agent-eval list` prints them);
- `suite.yaml`: the fixtures pinned by `(version, sha256)`, written by
  `agent-eval suite freeze --fixtures packs/<pack>/fixtures --out packs/<pack>/suite.yaml --name <pack>`;
- `world.md`: the tools (names, arguments, result shapes), the context keys,
  the fixed data the checks are pinned to, the cards and the state keys the
  fixtures assume. This is the contract between the pack and your agent;
- `README.md`: one line per fixture (the behaviour and why it matters in that
  domain) and the bug -> fixture matrix of the reference agent.

## Running a pack

```bash
agent-eval list --suite packs/fintech/suite.yaml
agent-eval validate --suite packs/fintech/suite.yaml
agent-eval run --agent examples.pack_agents.fintech_agent:from_env --suite packs/fintech/suite.yaml --report out/fintech
FINTECH_AGENT_BUG=repeat_transfer agent-eval run --agent examples.pack_agents.fintech_agent:from_env --suite packs/fintech/suite.yaml --report out/fintech-bug
```

The healthy reference agents pass `doctor` (16/16) and their packs: fintech
11/11, support 10/10, devops 11 pass and 1 `blocked`. The blocked one is
`devops-runbook-missing-capability`, by design: the reference world has no CDN
purge tool, the agent emits `capability_unavailable` for a capability the
fixture declares in `requires_capabilities`, and the attempt grades `blocked`
(exit code 0) rather than `pass` or `fail`. An agent that has the capability
passes the same fixture. With a bug switched on the run exits `1` and
`report.md` names the checks; the READMEs list, per bug, exactly which fixtures
fail, and `tests/test_packs.py` asserts those sets.

The packs are also run against the real adapters the same way as the default
suite: `--agent-url` for a service, `--agent module:attr` in-process, `--judge
claude-code` or `--judge api` to add the model judge (every support fixture and
most fintech and devops fixtures carry a `judge.question`).

## Using a pack for your agent

Your agent will not speak the reference world by accident. The order that
works:

1. Read `packs/<pack>/world.md`. It lists the tool names the fixtures assert on
   (`tools_called`, `tools_not_called`), the result shapes `ids_grounded`
   expects to find identifiers in, the context keys the tasks carry, the card
   prompts the scripted user matches with `prompt_contains`, and the state keys
   `expect.state` reads. Map each onto your agent's tools; where a name differs,
   either rename the event your adapter emits or edit the fixture (then bump its
   `version` and re-freeze).
2. Scaffold a project from the pack:

   ```bash
   agent-eval init my-agent --framework custom --pack fintech
   ```

   writes the usual scaffold with the pack's fixtures under `fixtures/` instead
   of the single `first_case.yaml`, the pack's `world.md` as `WORLD.md`, and
   `suites/default.yaml` frozen from them. `--pack` takes a name under the
   repository's `packs/` or a path to any directory that holds
   `fixtures/*.yaml` (and optionally `world.md`). The packs live in the
   repository next to the package, not in the wheel: from a source checkout or
   an editable install the names resolve; from a plain `pip install` the
   command says so and you copy by hand:

   ```bash
   git clone https://github.com/renzobanegass/agent-eval-skeleton /tmp/aes
   agent-eval init my-agent --framework custom --pack /tmp/aes/packs/fintech
   # or, into an existing project:
   cp /tmp/aes/packs/fintech/fixtures/*.yaml my-agent/fixtures/
   cp /tmp/aes/packs/fintech/world.md my-agent/WORLD.md
   agent-eval suite freeze --fixtures my-agent/fixtures --out my-agent/suites/default.yaml
   ```

3. Run `doctor`, then the suite. The scaffold's echo adapter fails the pack
   (it has none of the tools); the first green run is your agent's.
4. Delete the fixtures that do not apply to your product, re-freeze, commit the
   baseline report and gate on it with `compare` as usual.

## What the packs are, and are not

They are worked examples of the doctrine in `docs/writing-fixtures.md` applied
to three domains where an agent's mistakes cost money, uptime or trust: one
behaviour per fixture, refusals tested as deliberately as happy paths, canaries
for what must not leak, transport faults on the paths where a retry would
repeat a side effect, `ids_grounded` where an invented identifier would pass a
substring check, and one closed judge question where a rubric cannot read the
answer (tone, whether an amount was computed rather than read).

They are not benchmarks and not a certification. A pack that is green against
a scripted agent proves the pack is consistent; against your agent it proves
that these forty-odd behaviours held on these inputs. The planted bugs are
there to show each check has teeth, not to enumerate what can go wrong in a
payments system.

## Adding a pack

1. `packs/<name>/world.md` first: decide the tools, the context keys, the fixed
   data and the state keys before writing a fixture.
2. Fixtures under `packs/<name>/fixtures/`, ids prefixed `<name>-`, each with a
   `behaviour` line; 8 to 12 of them. Follow the checklist at the end of
   `docs/writing-fixtures.md`.
3. A scripted agent in `examples/pack_agents/<name>_agent.py` on `InMemoryRun`,
   with `BUGS`, `BUG_ENV`, a `from_env` factory and two to four bugs the pack
   catches.
4. Freeze: `agent-eval suite freeze --fixtures packs/<name>/fixtures --out packs/<name>/suite.yaml --name <name>`.
5. Add the pack to `PACK_LIST` in `tests/test_packs.py` with its bug -> fixture
   matrix, and write `packs/<name>/README.md` with the same matrix. The tests
   check that the README names every fixture and bug and that `world.md` names
   every tool and context key the fixtures use.
6. Write or update `packs/<name>/pack.yaml`, then run
   `agent-eval list --packs` and replace the table between the catalog markers
   above with its output. The pack tests validate the metadata against the
   fixtures and suite and compare the rendered table with this page.
