# Workflow: from shadow to live

Objective: switch to `mode: live` only when the drafts are good enough that approving them is
routine. Even in live mode every guest email is still approved by a person first.

## Checklist (all must be true)

- [ ] You reviewed at least 20 real drafts in shadow mode (`make review`).
- [ ] The edit rate is below 20% (`make report`, "Edited before approval"). Edits mean the
      rules or the wording are still off: fix `knowledge/` or `prompts/reply.md` first.
- [ ] The prices in `knowledge/group-pricing.yaml`, `fnb-packages.yaml` and `contracts.csv` are
      your real ones (`make doctor` shows no "example values" warning).
- [ ] `knowledge/signature.md` and `knowledge/disclosure.md` exist and are edited. The
      signature carries the line that the reply was prepared with AI assistance (EU AI Act
      Article 50).
- [ ] `make doctor` shows no FAIL. The mailbox ping passes and `data/imports/rates.csv` is
      refreshed on a schedule you control.
- [ ] `contacts.escalation_email` in `config/hotel.yaml` is set.
- [ ] Scheduling is set up with `make schedule ARGS="--all"` (see README, "Run it").

## Steps

1. Clear the shadow-era queue so nothing old goes out by surprise:
   ```bash
   python3 tools/review.py stale
   ```
2. Set `mode: live` in `config/hotel.yaml`. Only for the actions in `review.require_approval_for`.
3. Run one pass, approve one draft, send it to yourself first:
   ```bash
   make run
   python3 tools/review.py approve <id>
   python3 tools/review.py send
   ```
4. Check `quotes/<quote_id>.json` in the handoff folder has `"shadow": false`.

## Kill switch

Set `mode: shadow` (or `AGENT_MODE=shadow` in `.env`). The next pass and the next send are
blocked again. `config/agent.yaml` can make the agent stricter than `hotel.yaml`, never looser.
