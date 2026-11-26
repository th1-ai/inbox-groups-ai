# How Inbox Groups AI works

One loop: take a group request, work out the quote with rules, let the model write the
wording, queue the draft for your sales team. Rules decide every number and every escalation.
The model reads free text and writes sentences. It never sets a price.

```mermaid
flowchart TD
    A[New email] --> B{intake mode}
    B -- handoff --> C[queue/groups file from the router]
    B -- imap --> D[Prefilter: auto mail, own mail, newsletters]
    D --> E{quote number or known thread?}
    E -- yes --> G
    E -- no --> F[Gate prompt: is this a group request?]
    F -- no --> X[skipped, reason logged]
    F -- yes --> H[claim the email]
    C --> G[Extract prompt: dates, rooms, mix, guests, meals]
    H --> G
    G --> I{rooms}
    I -- under 5 --> R[return to router / skip]
    I -- 5 or more --> J[Rules: contract, availability, displacement, group rate, floor, meals, tax, total, terms]
    J --> K[Reply prompt: greeting and two paragraphs]
    K --> L[Code prints the quote table and terms; amount check]
    L --> M{any reason for a person?}
    M -- no --> N[pending_review]
    M -- yes --> O[needs_human, reasons listed]
    N --> P[person approves, edits or rejects]
    O --> P
    P --> Q[shadow: recorded, quote file with shadow true. live: send, quote file, thread]
```

## Modes

| Setting | Where | What it does |
|---|---|---|
| `mode: shadow` | `config/hotel.yaml` | Drafts and queues. Every write is blocked, approved or not. Default. |
| `mode: live` | `config/hotel.yaml` | Approved drafts can be sent with `tools/review.py send`. Still approval first. |
| `intake.mode: auto` | `config/agent.yaml` | Router folder when the router is running, else your mailboxes. Default. |
| `intake.mode: handoff` / `imap` | `config/agent.yaml` | Force one door. |

## What runs when

| Workflow | Command | Cadence (from `schedule:`) | Model calls |
|---|---|---|---|
| Quote loop | `tools/run.py --once` (job `main`) | every 5 minutes | gate (imap only), extract, reply |
| Review | `tools/review.py` | by hand | none |
| Report | `tools/report.py` | by hand | none |

`make schedule ARGS="--all"` prints one scheduler snippet per job.

## Idempotency

- `(source, external_id)` is unique in the store, and the external id is the contract's
  `dedup_key`. The same email by handoff and by mailbox is one item.
- Each model stage is cached on the item (`_gate`, `_extract`, `_reply`, `_quote_id`), so a
  run that pauses on an `interactive` prompt resumes at the missing stage.
- The quote number is taken after the last model stage answers, so a pause never burns one.
  `store.next_sequence("quote")` never moves on `--dry-run`. A re-quote keeps its number and
  raises `version`.
- A claim in the handoff folder is an exclusive create. It is taken only after the gate has
  answered. In handoff mode the claim is a rename out of `queue/groups/`.
- `--dry-run` works on an in-memory copy of the database. The handoff folder, the quote
  exports and the attachments folder are untouched. It still writes log lines to `data/logs/`.

## Design decisions (where the spec was silent)

- **Quote date.** The quote number and the option date use the date the email arrived, not the
  date the draft was made. A re-run gives the same quote.
- **Contract rate is not lifted to the floor.** The floor guards the computed group rate.
- **Partly inside a contract.** If any night is outside the contract dates, no contract rate is
  used, the group rate is, and a person decides.
- **A failed room type is not priced.** A type with too few rooms (or closed) on a night gets
  no line for that night, is listed under "Not quoted", and a person decides. The total stays
  the sum of the lines.
- **Release and option dates.** The release date is arrival minus `groups.release_days`, never
  earlier than the quote date. The option date is the quote date plus `groups.option_days`,
  never later than the release date.
- **Rooms from guests.** With no room count, rooms = guests divided by
  `groups.guests_per_room_default`, with a note. With meals asked and no guest count, a person decides.
- **No quote, no draft.** An acceptance, a missing date or an extract that failed gives a
  `needs_human` item with an empty draft. `approve` refuses it. A person writes the reply.
- **Quote status in the handoff file.** A reply that accepts or asks something sets the quote to
  `replied`; a clear "no" sets `declined`. `booked` and `expired` belong to the follow-up agent.
- **Languages.** The fixed parts of the email (table headings, terms) exist in English and
  Spanish. Add a language in `tools/quotes.py` (`LABELS`).
- **Mock answers** are named after the local part of the email's Message-ID
  (`fixtures/expected/<task>/grp-01.json`).
