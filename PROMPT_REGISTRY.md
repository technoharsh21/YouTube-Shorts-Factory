# Prompt Registry

AI prompts must be versioned and stored in:

```text
prompts/
  moment-selection/
  narration/
  metadata/
```

Every AI request records:
- prompt name
- prompt version
- provider
- model

Prompt changes must be traceable.

Do not embed large prompts directly in business logic unless there is a documented reason.

When changing a prompt:
1. create a new version
2. document the change
3. keep old versions for reproducibility
4. update any relevant tests
