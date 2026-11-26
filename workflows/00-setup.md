# Workflow: first-run setup

Objective: get Inbox Groups AI from a fresh clone to a working shadow-mode agent that
reads your group requests and drafts quotes, without sending anything.

## Inputs

- The hotel's rooms, rates and room types (a PMS export is enough).
- Access to the sales mailbox (an app password, not the account password), if you want
  to read real mail. Not needed for the demo.
- Group prices, meal prices, group terms and any corporate contracts.

## Steps

1. **Install and look around.**
   ```bash
   make setup
   make demo
   ```
   `make demo` runs on sample files only and ends with a `DEMO OK` line. If it does not,
   read `workflows/99-troubleshooting.md` before going on.

2. **Fill in the hotel.** Edit `config/hotel.yaml`: name, time zone, `currency`,
   `languages` (the languages your team can read; the first is the default), rooms.
   Leave `mode: shadow`.

3. **Write the knowledge files** (see `knowledge/README.md`). Copy each example and edit:
   ```bash
   cp knowledge/property.example.md knowledge/property.md
   cp knowledge/faq.example.md knowledge/faq.md
   cp knowledge/group-pricing.example.yaml knowledge/group-pricing.yaml
   cp knowledge/fnb-packages.example.yaml knowledge/fnb-packages.yaml
   cp knowledge/group-terms.example.md knowledge/group-terms.md
   cp knowledge/contracts.example.csv knowledge/contracts.csv
   cp knowledge/signature.example.md knowledge/signature.md
   ```
   `group-pricing.yaml` holds the size bands, season overrides, floors and tax rate.
   `room_type_id` values in the floors and in `contracts.csv` must match the ids in
   `rooms.csv` (or `fixtures/hotel/room_types.json` for the sample data).

4. **Connect the rates.** Export `rooms.csv` and `rates.csv` from the PMS into
   `data/imports/` and set `systems.pms.adapter: csv` in `config/hotel.yaml`. Columns are in
   `docs/integrations.md`. The agent only reads them. It never writes to the PMS.

5. **Connect the mailbox** (optional now, needed to read real mail). Put the variables
   from `.env.example` in `.env`, set `systems.email.adapter: imap`, and list the mailbox
   under `mailboxes:` in `config/agent.yaml`. A second mailbox gets its own `env_prefix`.

6. **Choose the intake.** Alone: leave `intake.mode: auto` and run
   `python3 tools/handoff.py init` so approved quotes can be shared with a follow-up agent.
   With a router: point `handoff.dir` at the router's folder.

7. **Check.**
   ```bash
   make doctor
   ```
   Fix every `FAIL`. A `WARN` about example values means the prices are still the sample ones.

8. **First real pass, as a dry run.**
   ```bash
   make run ARGS="--dry-run"
   ```
   If `llm.provider` is `interactive` the run stops with exit code 3 and parks a prompt in
   `data/pending/`. Answer it as `CLAUDE.md` describes, then run the same command again.

## Edge cases

- `make doctor` fails on `.env` with an empty `.env`: expected until you add credentials.
- A room type in `contracts.csv` that is not in the PMS is never matched. Check the ids.
