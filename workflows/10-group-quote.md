# Workflow: turn a group request into a quote

Objective: for every group or corporate request, produce a priced quote draft (rooms and
meals, terms) that your sales team can check and send.

## Inputs

- New mail, from the router's handoff folder or from the mailboxes in `config/agent.yaml`.
- `knowledge/group-pricing.yaml`, `fnb-packages.yaml`, `group-terms.md`, `contracts.csv`.
- Rates and availability from the PMS adapter (read only).

## Steps

1. **Run one pass.**
   ```bash
   make run
   make run ARGS="--limit 5"       # first five emails only
   make run ARGS="--dry-run"       # compute everything, write nothing
   ```
   The pass prints one line, for example `8 items processed, 7 drafted, 0 sent (shadow)`.

2. **What each email goes through** (code: `tools/pipeline.py`):
   1. Intake. In imap mode the shared prefilter drops auto mail, our own mail and
      newsletters. A quote number such as `Q-GRP-20270302-0001` in the subject, or a reply in
      a thread this agent started, is matched without a model. Anything else goes to the
      gate prompt (`prompts/gate.md`): "Is this a request for 5 or more rooms, a group stay,
      or a corporate rate?" The email must pass with confidence of `intake.gate_confidence`.
   2. Extract (`prompts/extract.md`): dates, rooms, room mix, guests, meals, company.
   3. Rules, no model (`tools/group_engine.py`): size check, corporate contract, availability
      and displacement, group rate, floors, meals, tax, total, terms.
   4. Reply wording (`prompts/reply.md`): a greeting and two short paragraphs.
   5. The quote table and terms are printed by code around that wording. The draft is checked
      for any price the model made up.

3. **Read how a number was made.** Every price has one line in the item's events, for
   example `Double 14 May: BAR 239 x 0.88 = 210.32 -> 210 (floor 180)`:
   ```bash
   python3 tools/review.py show <id>
   ```

4. **Handle the outcomes.**
   - `pending_review`: a clean draft. Read it, then `workflows/80-review.md`.
   - `needs_human`: the draft (if any) is there, and `reasons` say why a person decides:
     a block above `groups.max_auto_rooms`, a night where the group takes more than
     `groups.max_share_of_available` of what is left, a discount ask, a contract outside its
     dates, a rate or room type missing, low extract confidence, a language outside
     `hotel.languages`, or a quote reply that accepts, declines or asks a question.
   - `skipped`: not a group request. The reason is in the item events.
   - Under `groups.min_rooms` rooms: handed back to the router ("under 5 rooms: enquiry
     desk"), or skipped when you run without a router.

5. **A reply with changes** (a quote number or the same thread) makes version 2 of the same
   quote. The earlier version becomes `replied`. A quote number is never reused or skipped.

6. **An acceptance** goes to a person with the reason `group accepted: create the block in
   the PMS`. The agent never creates the block.

## Expected output

A `data/exports/group-quotes/<quote_id>.md` copy of each quote, items in `data/agent.db`,
and (in handoff mode) a `done/groups/<date>/<id>.json` file per handled email.

## Edge cases

- A stay that crosses a season override date without a rate on one night is flagged by name.
- A meal for fewer guests than its `min_guests` is left out with a note in the quote.
- `Meeting space` in the email adds a note for the events desk. It is not priced here.
- Attachments are saved to `data/attachments/<dedup_key>/` (imap mode) and listed in the
  draft notes. A person reads them.
