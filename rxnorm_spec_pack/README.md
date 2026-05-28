# RxNorm Pipeline Spec Pack

Use these files as the source of truth for spec-driven development.

Suggested workflow:
1. Read `00_master_spec.md` first.
2. Implement one stage at a time in the order listed in the specs.
3. Keep code changes tied to acceptance criteria.
4. Do not expand scope beyond the explicit non-goals.
5. Update the specs before changing behavior.

Recommended branch flow:
- `spec/` branch for drafting
- `feat/<stage-name>` branches for implementation
- merge only after acceptance criteria pass
