# Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| `make demo` does not print `DEMO OK` | dependencies missing | `make setup`, then read the last lines it printed |
| `autonomy.reply_email is 'send'` | the setting is locked | set `autonomy.reply_email: draft` in `config/agent.yaml` |
| `handoff folder ../inbox-handoff not found: run inbox-router-ai setup or set intake.mode: imap` | `intake.mode: handoff` and no folder | run the router setup, or set `intake.mode: auto` or `imap` |
| Run exits with code 3 | an `interactive` prompt is parked | answer `data/pending/*.prompt.md` as `CLAUDE.md` says, run again |
| Every request is `needs_human` with "no rate for ..." | `rates.csv` does not cover the dates | export rates for those dates into `data/imports/` |
| "no room types found" in `make doctor` | `rooms.csv` missing or empty | export it; the id column must match your `room_type_id` values |
| A contract never applies | sender domain or company differs | check `email_domain` and `company` in `contracts.csv`; dates must cover the whole stay |
| A request is skipped as "not a group request" | gate under `intake.gate_confidence`, or under 5 rooms | read the reason in `python3 tools/review.py show`; lower `gate_confidence` only after reviewing several |
| Quote total looks wrong | a rule, not the model | read the formula lines in the item events; fix `group-pricing.yaml` |
| "draft mentions an amount that is not in the quote" | the model wrote a price | edit the draft; the table amounts are always right |
| Mailbox ping fails | wrong app password or host | check the `<PREFIX>EMAIL_*` and `*_IMAP_HOST` variables in `.env` |
| Two mailboxes read the same account | an empty `env_prefix` on both | give the second mailbox its own prefix (`SALES_`) |

When you fix something new, add a row here.
