# Domain Patterns: LLM Graph vs Deterministic Workflow

This template supports two complementary patterns. Choosing the right one is a design decision, not an implementation detail.

## Pattern 1: LLM Graph (Open-Ended Questions)

Use this when the problem is conversational, ambiguous, or exploratory.

Typical scenarios:
- Q&A assistants
- Reasoning over user intent
- Tool-assisted answers where the next step is not known upfront

Current implementation in this template:
- `src/agent_starter_demo/infrastructure/graph/`
- `src/agent_starter_demo/agent.py`
- `src/agent_starter_demo/infrastructure/tools/`

Characteristics:
- An iterative loop (`llm_call` → `tools` → `llm_call`), ended by the
  provider's stop reason; an optional critic (`reflect`) exists but is not wired
- Non-deterministic natural language outputs
- Great UX for open-ended questions

## Pattern 2: Deterministic Workflow (Structured and Auditable)

Use this when the process must be explicit, reproducible, and auditable.

Typical scenarios:
- Compliance checks
- Structured data validation pipelines
- Approval flows and state transitions

Starter implementation in this template:
- `src/agent_starter_demo/domain/workflows/state.py`
- `src/agent_starter_demo/domain/workflows/actions.py`
- `src/agent_starter_demo/domain/workflows/validators.py`
- `src/agent_starter_demo/domain/workflows/audit.py`

Characteristics:
- Explicit state machine transitions
- Pydantic contracts for input/output
- Timestamped audit events
- Deterministic business behavior

## Pattern 3: Deterministic Policy Inside a Non-Deterministic Loop

The two patterns above are alternatives. This one is a composition, and it is the
answer to the question "the agent must never issue a refund before verifying the
customer — where does that rule live?"

Not in the prompt. A prompt buys *probabilistic compliance*: it usually works, and
it fails exactly when the conversation is unusual, which is when it matters. A
precondition that refuses the tool call buys a *deterministic guarantee* that holds
regardless of what the model decided.

The rule therefore splits across two layers, and the split is the point:

- The **decision** is pure and lives in `src/agent_starter_demo/domain/policy/`. It is
  a function of the tool name, its arguments, and the facts established so far. No
  model, no network, no framework — so the guarantee is testable directly.
- The **enforcement** needs to intercept a real tool call, so it lives in
  `src/agent_starter_demo/infrastructure/graph/hooks.py` and imports LangGraph.

The test that proves it is not "the policy returns DENY" but "the tool function was
never called". That is what separates enforcement from advice.

### Switching it on

The policy is off by default — a template cannot ship business rules — but it is
one argument away:

```python
from agent_starter_demo.agent import Agent
from agent_starter_demo.domain.policy.preconditions import PolicyEngine, Precondition

policy = PolicyEngine(
    preconditions=(
        Precondition(
            tool="process_refund",
            requires_fact="get_customer:succeeded",
            reason="Verify the customer with get_customer first.",
            escalate_to="human_review",
        ),
    )
)
agent = Agent(policy=policy)
```

`"get_customer:succeeded"` is the fact name `envelope_facts` produces, the default
extractor: every tool result that parses as an `OK` envelope establishes
`"<tool>:succeeded"`. An `EMPTY` result establishes nothing, because a lookup that
matched nothing has verified nothing. Pass `facts_from_state=` to `build_graph` for
a different fact vocabulary.

A denial reaches the model as a `ToolResultEnvelope`, with the category the decision
chose — `BUSINESS` for a policy verdict, `VALIDATION` for a malformed argument the
model can fix — and the `escalate_to` target in both the message and `detail`.

### Pure or not: where each concern lands

| Concern | Pure (`domain/`) | Not pure (`application/` or `infrastructure/`) |
|---|---|---|
| Loop control | `next_action(stop_reason)` | Reading `response_metadata` and routing a graph edge |
| Tool errors | `ErrorCategory`, `is_retryable_for`, `categorise_exception`, the envelope | Catching what a tool raised and handing it to the mapper |
| Preconditions | `PolicyEngine.decide` | The hook that short-circuits `ToolNode` |
| Escalation | `evaluate_escalation`, the `Handoff` | Enqueuing to a review queue |
| Confidence | `route`, thresholds, stratified sampling | Persisting the queue |
| Context | `trim_tool_output`, `CaseFacts.render` | Injecting the block into a `SystemMessage` |
| Retry | `decide_retry`, the feedback text | The loop that re-prompts a model |

The rule of thumb is the same one in `.github/domain-boundaries.md`: if it imports
the framework, it is infrastructure. A policy that needs a framework to *decide* is
a policy you cannot test.

## Decision Rule

Use LLM Graph when:
- The main value is understanding and generating language.
- The path to an answer is flexible.

Use Deterministic Workflow when:
- Output shape and transitions must be controlled.
- You need traceability for audit/compliance.

Use both (hybrid) when:
- A deterministic workflow needs a single open-ended step.
- A conversational agent triggers a strict downstream process.

## Anti-Patterns

- Putting compliance-critical decisions only inside a prompt.
- Hiding deterministic business rules in tool descriptions.
- Using workflow modules to call the LLM directly.

## Learn More (LangChain)

- Main docs: https://docs.langchain.com/
- LangChain overview and concepts: https://docs.langchain.com/oss/python/langchain/overview
- LangGraph overview: https://docs.langchain.com/oss/python/langgraph/overview
