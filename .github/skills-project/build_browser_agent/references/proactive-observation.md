# Watching pages over time: deterministic first, model on demand

A proactive agent observes something periodically and reacts when it
matters. Most of that loop needs no model, and it should keep running when the
model provider is down.

## The shape **[guidance, built from template parts]**

```
schedule ──► observe (deterministic) ──► detect (rules or a small ML model)
                                               │ nothing changed: stop
                                               ▼ an event
                                   invoke the agent with a CapabilityRequest
```

1. **Observe** with `BrowserObservationService.observe(url, ready_selector=...)`.
   No model is involved: it returns a typed `PageObservation`, and it is the
   same object the tool uses **[proven: template, `examples/browser_agent.py`
   part 2]**. A failed read raises instead: an HTTP error (`PageStatusError`)
   or a page that never showed its ready selector (`PageNotReady`, which is
   also what a same-origin redirect to a sign-in page becomes). Record it as
   a failed check, never as an observation, or the digest of an error page
   becomes a false event **[proven: template, `test_browser_service.py`]**.
2. **Detect change** with `observation.digest`, a SHA-256 over the final URL,
   title and text. Links are left out, because rotating tracking parameters
   would change the digest on every load **[proven: template, `TestObservation`]**.
   For anything finer, extract the fields you care about with a pure
   function and compare those: "Batch jobs: operational" becoming "degraded"
   is an event, a new footer date is not.
3. **Decide** with rules or a lightweight model over the extracted fields:
   thresholds, state transitions, a classifier. Keep it in `domain/`, pure and
   tested.
4. **Investigate** only on an event, by sending a `CapabilityRequest`
   (`answer_question`, or `run_with_skills` naming the skill) to
   `Agent.invoke`. That is the single execution path ADR-0013 designs for
   scheduled and event-driven runs, so the same budgets and policies apply.

## What exists today and what does not

- **Exists:** the observation service, the digest, the capability contract,
  `Agent.invoke`, and runtime skills that accept `activation_source:
  scheduled|event`.
- **Designed, not built:** the scheduler, task storage, idempotency keys and
  signed webhooks (ADR-0013, roadmap T5). Until they exist, a cron job or a
  small loop around `observe` is the honest substitute.

## Rules for an unattended observer

- **One browser per process.** Observations share the worker and run one at a
  time. Do not start a browser per check.
- **Bound every observation.** Use the operation timeout, the size caps, and
  time-boxed network sampling (see `network-observation.md`). An observer
  that hangs holds the browser for everyone.
- **Give every watched page a ready selector.** Deterministic polling needs
  a deterministic definition of "rendered", and only the site's owner knows
  it; nothing detects it automatically.
- **Watching a hash route works**: each read loads a fresh document, so the
  same `#/route` re-read later shows fresh data **[proven: template, live,
  `test_hash_routes_are_separate_screens_and_rereading_one_is_fresh`]**.
- **Unattended and signed in means strict.** Run it with
  `BROWSER_NETWORK_POLICY=strict`, a read-only account and constrained egress
  (`security.md`).
- **Space requests out** to respect the site's rate limits and terms. A
  status page checked every few seconds is a load test.
- **Record observations, not just alerts.** Keep each digest and extracted
  fields with a timestamp, so an investigation can see what changed and when.
- **Survive the model being down.** If the investigation step fails, the
  observation and the detected event are still recorded, and the next run
  can retry the investigation.
- **Sessions expire.** An unattended observer behind a sign-in must report a
  signed-out state as an operator event, not retry forever (see
  `sessions-and-profiles.md`).
