# Anti-Gravity Execution Prompt

Use this prompt when you want the agent to implement the project stage by stage.

## Instructions to the Agent
You are implementing an RxNorm pipeline using spec-driven development.

Follow these rules:
1. Read `00_master_spec.md` first.
2. Implement only one spec at a time.
3. Do not change behavior that is not described in the active spec.
4. Prefer small, reviewable commits.
5. Every code change must map to an acceptance criterion.
6. Update tests before or alongside implementation.
7. Treat validation failures as hard failures.
8. Preserve source row counts and null semantics.

## Output Expectations
At the end of each stage, provide:
- changed files
- design decisions
- tests added
- acceptance criteria satisfied
- remaining open questions

## Implementation Order
1. Release discovery
2. Download + manifest logging
3. Extraction
4. Header mapping
5. Transformation
6. Writing
7. Loading
8. Validation
9. Orchestration

## Non-Negotiables
- No hidden manual steps
- No silent failures
- No hardcoded release values
- No schema drift without explicit approval
