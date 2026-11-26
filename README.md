# Inbox Groups AI - "The Block Builder"

Turns a group or corporate request into a full quote: rooms per night by room type, the group rate for that size and season, breakfast, lunch, dinner or coffee breaks per person, and the terms that go with a group (deposit, release date, how many rooms can drop). Your sales team gets a ready draft to check and send.

Open source, MIT licence. Part of the Inbox Engine pack. Works on its own, or fed by the pack's router.

**Contents:** [What it does](#what-it-does) | [Who it's for](#who-its-for) | [How it works](#how-it-works) | [What you need](#what-you-need) | [Quick start](#quick-start-5-minutes-no-credentials) | [Set up with Claude Code](#set-up-with-claude-code) | [Connect your systems](#connect-your-systems) | [Run it](#run-it) | [Go live](#go-live) | [Guardrails](#guardrails-and-safety) | [Customising](#customising) | [Troubleshooting](#troubleshooting-and-faq) | [Measuring](#measuring-the-benefit) | [About](#about)

## What it does

**What it does.** Turns a group or corporate request into a full quote: rooms per night by room type, the group rate for that size and season, breakfast, lunch, dinner or coffee breaks per person, and the terms that go with a group (deposit, release date, how many rooms can drop). Corporate senders with a contract get their contracted rate. Your sales team gets a ready draft to check and send.

**What it won't do.** Never confirms or blocks rooms in your PMS, and never sends without your team's OK. Very large blocks, dates where the group would take most of the hotel, and price negotiations go to your sales team with the numbers already worked out.

**Why it matters.** Group quotes take a salesperson an hour of spreadsheets, and the group usually asks three hotels at once. The first clear answer often wins.

**What to expect.** A priced group quote, rooms and F&B, ready for approval the same day the request lands.

In practice, for each request you get:

- a draft reply with a quote table (one line per night and room type, one line per meal, taxes, total);
- the terms: deposit and when it is due, the release date, how many rooms the group can drop, the date the quote stays open, and a plain statement that rooms are not held until the group confirms in writing;
- a quote number such as `Q-GRP-20270302-0001` in the subject, so a reply is matched to its quote;
- one line per price showing how it was worked out;
- a list of reasons when a person must decide before the draft goes anywhere.

## Who it's for

- Hotels of any size that get group, corporate or event-party requests by email: tour operators, sports teams, wedding and reunion parties, company training weeks.
- The sales or reservations person who today builds those quotes by hand from rate sheets.
- Hotels with corporate contracts: a sender whose email domain or company name is in `knowledge/contracts.csv` gets the contracted rate, as long as the whole stay is inside the contract dates.

It is not for single bookings (use `inbox-enquiry-ai`), meeting rooms and weddings (use `inbox-events-ai`), or booking changes (use `inbox-changes-ai`). Requests for fewer than 5 rooms are handed back, so a mixed mailbox still works.

## How it works

```mermaid
flowchart LR
    A[Email] --> B[Intake: router file or your mailbox]
    B --> C[Extract the facts: model]
    C --> D[Price it: rules, no model]
    D --> E[Write the wording: model]
    E --> F[Quote table and terms: code]
    F --> G[Review queue]
    G --> H[Your team approves]
```

The model reads the email and writes sentences. Rules do the arithmetic and decide when a
person must look. The full picture is in `docs/how-it-works.md`.

**Modes.** `mode: shadow` (the default) drafts and queues and writes nothing outside this
folder: approving a draft is recorded, nothing is sent. `mode: live` lets approved drafts go
out with `python3 tools/review.py send`. In this release every guest email is a draft that a
person approves; the setting that would send without approval is refused.

**The review loop.** Each item waits as `pending_review` (a clean draft) or `needs_human`
(a person decides, with the reasons shown). You approve, edit or reject with
`tools/review.py`. Edits are stored so you can see what the agent keeps getting wrong.

**What runs when.**

| Workflow | Command | Cadence | Provider |
|---|---|---|---|
| Quote loop | `tools/run.py --once` | every 5 minutes (`schedule:` in `config/agent.yaml`) | your choice: `interactive`, `claude-code` or `anthropic` |
| Review | `tools/review.py` | whenever your team works the queue | none |
| Report | `tools/report.py` | whenever you want it | none |

**Part of a pack.** Inbox Groups AI is one of nine repos that share a handoff folder. The
router reads the mailbox and hands each email to the right agent. Without a router, this
agent reads its own mailboxes. See [About](#about) for the other eight.

**Sub-agents.** None. There is no coach layer in this agent.

## What you need

| You need | For | Time |
|---|---|---|
| Python 3.11 or newer | everything | 2 min |
| A Claude Code subscription, or your own Anthropic API key | the model steps (see [Run it](#run-it)) | 5 min |
| A PMS export of room types and rates (`data/imports/rooms.csv`, `data/imports/rates.csv`) | prices and availability | 15 min |
| Your group pricing, meal prices, terms and contracts | `knowledge/` files | 30 min |
| A sales mailbox with an app password (IMAP and SMTP) | reading real mail | 10 min |

You do not need any of the last three to try it. The demo uses sample files.
Allow about an hour to go from clone to a first real draft.

## Quick start (5 minutes, no credentials)

```bash
git clone <this repo> inbox-groups-ai
cd inbox-groups-ai
make setup
make demo
```

`make demo` reads 11 sample emails for a made-up hotel, "The Marlow House" (120 rooms, USD),
quotes the group requests, and shows a second run where a router hands over three files.
It sends nothing. You should see this:

```text
Inbox Groups AI demo, part 1 of 2: standalone, 11 sample emails read like a mailbox

  grp-01: "Group stay 13-16 May, 24 guests" -> pending_review  Q-GRP-20270302-0001 v1  USD 12,337.92
  grp-02: "Corporate rate for June training week" -> pending_review  Q-GRP-20270303-0002 v1  USD 7,795.20
  grp-03: "Block of 60 rooms 20-23 May for our football" -> needs_human  Q-GRP-20270303-0003 v1  USD 55,440.00
      person decides: block above 40 rooms (60 asked)
      person decides: group takes 62% of what is left on 20 May
  grp-04: "15 rooms for a training course 24-27 May" -> needs_human  Q-GRP-20270304-0004 v1  USD 11,541.60
      person decides: guest asked for a better price
  grp-05: "Re: Your group quote for 13-16 May [Q-GRP-20" -> pending_review  Q-GRP-20270302-0001 v2  USD 15,476.16
  grp-06: "Rooms for a family reunion" -> skipped: gate: not a group request (other, 0.90)
  grp-07: "Spa day for two" -> skipped: gate: not a group request (other, 0.97)
  grp-08: "Automatic reply: Group stay 13-16 May" -> skipped: auto mail (Auto-Submitted: auto-replied)
  grp-09: "Re: Your group quote for 13-16 May [Q-GRP-20" -> needs_human
      person decides: group accepted: create the block in the PMS
  grp-10: "Demande de devis pour un groupe" -> needs_human  Q-GRP-20270309-0005 v1  USD 8,668.80
      person decides: guest wrote in fr, not in hotel.languages
  grp-11: "Cotización para un grupo de 12 habitaciones" -> pending_review  Q-GRP-20270309-0006 v1  USD 10,402.56

4 of 8 items need a person to decide first; 3 emails were not group requests.
Quotes made:
  Q-GRP-20270302-0001 v1 replied  12 rooms 2027-05-13 to 2027-05-16  USD 12,337.92
  Q-GRP-20270303-0002 v1 draft    8 rooms 2027-06-08 to 2027-06-13  USD 7,795.20
  Q-GRP-20270303-0003 v1 draft    60 rooms 2027-05-20 to 2027-05-23  USD 55,440.00
  Q-GRP-20270304-0004 v1 draft    15 rooms 2027-05-24 to 2027-05-27  USD 11,541.60
  Q-GRP-20270302-0001 v2 accepted 15 rooms 2027-05-13 to 2027-05-16  USD 15,476.16
  Q-GRP-20270309-0005 v1 draft    10 rooms 2027-06-07 to 2027-06-10  USD 8,668.80
  Q-GRP-20270309-0006 v1 draft    12 rooms 2027-06-14 to 2027-06-17  USD 10,402.56
Attachable copies: data/demo/group-quotes/

Demo part 2 of 2: fed by a router, 3 handoff files in the sample folder

  grp-06: "Rooms for a family reunion" -> returned: under 5 rooms: enquiry desk
  grp-02: "Corporate rate for June training week" -> pending_review  Q-GRP-20270303-0001 v1  USD 7,795.20
  grp-01: "Group stay 13-16 May, 24 guests" -> pending_review  Q-GRP-20270302-0002 v1  USD 12,337.92

Handoff folder after the run: 2 done, 1 returned, 0 still claimed.

Nothing was sent: mode is shadow, and the demo never calls send().
Next: `make review` to see the drafts, or read workflows/10-group-quote.md.

DEMO OK — 8 items processed, 7 drafted, 0 sent (shadow)
```

Read it like this:

- `pending_review` is a clean draft. `needs_human` lists why a person decides first.
- `grp-05` is a reply that changes a quote: same number, `v2`.
- Three emails were not group requests (a 3 room family, a spa question, an out of office).
- In part 2 the request for 3 rooms is returned to the router, and two quotes are drafted.

Look at what it made:

```bash
python3 tools/review.py quotes        # every quote and its status (after `make run`)
ls data/demo/group-quotes             # one attachable .md copy per quote
```

`make demo` keeps its own database in `data/demo/`, so running it twice shows the same thing.

## Set up with Claude Code

Open `claude` in this folder. It reads `CLAUDE.md` and this README. Paste one prompt per phase.
Each phase names the workflow Claude follows.

**Phase 1: setup.** Workflow: `workflows/00-setup.md`.

```text
Read workflows/00-setup.md and set up this agent for our hotel. Ask me for the hotel name,
time zone, currency and languages, then run make setup, make demo and make doctor. Stay in
shadow mode.
```

**Phase 2: group prices.** Workflow: `workflows/00-setup.md`, step 3.

```text
Help me fill in knowledge/group-pricing.yaml, fnb-packages.yaml, group-terms.md and
contracts.csv. Ask me for our group discounts by size, any high season dates with no
discount, our minimum rate per room type, our meal prices and our deposit terms. Then run
make doctor and show me what it says.
```

**Phase 3: rates.** Workflow: `workflows/00-setup.md`, step 4.

```text
We use <your PMS>. Help me export rooms and rates into data/imports/rooms.csv and rates.csv
and switch systems.pms.adapter to csv. Check the room type ids match the ones in my pricing
files, then run make doctor.
```

**Phase 4: the mailbox.** Workflow: `workflows/00-setup.md`, steps 5 and 6.

```text
Connect the sales mailbox over IMAP. Walk me through making an app password and filling
.env. If we have a second mailbox, give it its own prefix. Then run make doctor.
```

**Phase 5: first real run.** Workflow: `workflows/10-group-quote.md`.

```text
Run make run ARGS="--dry-run", then make run. If it stops for an interactive prompt, answer
it. Then show me each draft: who wrote in, the dates, the rooms, the total, and why a
person has to decide, if they do.
```

**Phase 6: review.** Workflow: `workflows/80-review.md`.

```text
Help me work the review queue. For each draft read it back to me, and only approve, edit or
reject when I say so.
```

**Phase 7: go live.** Workflow: `workflows/90-go-live.md`.

```text
Walk me through the go-live checklist. Do not switch to live until every box is ticked and I
say so.
```

With `llm.provider: interactive` (the default) the agent does not call a model: it writes each
question to `data/pending/` and exits with code 3, and Claude answers it in your session.
That costs nothing extra and shows how the agent thinks.

## Connect your systems

Every connector is `built`, `universal` or `stub`. `make doctor` tells you what works on your machine.

| System | Adapter | Status | How to test |
|---|---|---|---|
| Email | `mock` | universal | `make demo` |
| Email | `imap` (IMAP read, SMTP send) | **universal**, works with any provider | `make doctor` |
| Email | `gmail` | built, optional | `make doctor` |
| PMS | `mock` | universal | `make demo` |
| PMS | `csv` (`data/imports/rooms.csv`, `data/imports/rates.csv`) | **universal**, works with any PMS | `make doctor` |
| Handoff folder | filesystem | universal | `python3 tools/handoff.py status` |
| PMS write (block or hold rooms) | none | stub, never called | |
| Revenue forecast for displacement | none | stub | |

Details and the CSV columns are in `docs/integrations.md`.

### Email: IMAP and SMTP (universal)

Put these in `.env` (use an app password, never the account password):

```text
EMAIL_ADDRESS=sales@example.com
EMAIL_PASSWORD=<app password>
IMAP_HOST=imap.example.com
SMTP_HOST=smtp.example.com
```

Then in `config/hotel.yaml` set `systems.email.adapter: imap`. The agent reads the mailbox
without marking mail as read, moving or deleting it.

**Several mailboxes.** List each under `mailboxes:` in `config/agent.yaml` with an
`env_prefix`. A mailbox with the prefix `SALES_` reads `SALES_EMAIL_ADDRESS`,
`SALES_EMAIL_PASSWORD`, `SALES_IMAP_HOST` and so on, and never the plain variables. Replies go
out from the mailbox the email arrived on.

### PMS: CSV export (universal)

Put `data/imports/rooms.csv` (`id, name, count`) and `data/imports/rates.csv` (`date, room_type_id, price, available`) in
`data/imports/`, and set `systems.pms.adapter: csv`. `price` is your public rate (BAR) for that night
and `available` the rooms still free. Refresh the files as often as your rates change. The
agent only reads them. It never writes to the PMS, so blocking rooms stays a person's step.

### The handoff folder (the router and the other agents)

```bash
python3 tools/handoff.py init       # create the folder next to this repo (no router needed)
python3 tools/handoff.py status     # what is in it
```

With `intake.mode: auto` (the default) the agent reads the router's files when the router is
running and its own mailboxes when it is not. Approved quotes are written to the `quotes` folder in the
folder so a follow-up agent can chase them.

## Run it

```bash
make run                             # one pass
make run ARGS="--limit 5"            # the first five emails only
make run ARGS="--dry-run"            # compute everything, write nothing
make watch                           # keep running every 5 minutes
make review                          # what is waiting for your team
python3 tools/review.py show <id>    # the draft, the reasons and how each price was made
python3 tools/review.py approve <id>
python3 tools/review.py edit <id> --body-file better.txt
python3 tools/review.py reject <id> --reason "wrong rate"
make report                          # what the agent did
```

A dry run works on an in-memory copy of the database and writes nothing to the handoff
folder, the quote exports or the attachments. It still writes log lines to `data/logs/`.

**Scheduling.** The job list lives in `config/agent.yaml` under `schedule:`. Print the snippet
for your machine:

```bash
make schedule ARGS="--all"                       # cron (Linux, Mac)
make schedule ARGS="--all --target launchd"      # Mac that sleeps and wakes
make schedule ARGS="--all --target systemd"      # Linux server
```

It prints one job, `main`, every 5 minutes, and nothing is installed. Paste it where the first
line says. The output looks like this (paths differ):

```text
# job: main  cadence: every-5-min  (from config/agent.yaml schedule.main)
# inbox-groups-ai-main: tools/run.py --once (every-5-min)
# Install with:  crontab -e     Check with:  crontab -l
*/5 * * * * cd /home/you/inbox-groups-ai && /home/you/inbox-groups-ai/.venv/bin/python tools/run.py --once >> /home/you/inbox-groups-ai/data/logs/cron.log 2>&1
```

**Subscription or API.** `llm.provider: interactive` uses your open Claude Code session and costs
nothing extra, but needs you present. `claude-code` runs the `claude` command on your own login,
which suits a Mac or a small server on a schedule. Automated use of a personal Pro or Max
subscription is subject to Anthropic's usage policy and rate limits. For production volume, use
`anthropic` with your own `ANTHROPIC_API_KEY`. Nothing in this repo uses anyone else's account.

## Go live

Do this only after real drafts have been reviewed in shadow mode. The checklist is
`workflows/90-go-live.md`. In short:

1. At least 20 real drafts reviewed, and an edit rate under 20% in `make report`.
2. Your own prices in `knowledge/` (`make doctor` shows no "example values" warning).
3. `knowledge/signature.md` and `knowledge/disclosure.md` written, with the AI-assistance line.
4. `make doctor` has no FAIL.
5. Clear the shadow-era queue: `python3 tools/review.py stale`.
6. Set `mode: live` in `config/hotel.yaml`, run one pass, approve one draft, send it to yourself.

**Kill switch:** set `mode: shadow` or `AGENT_MODE=shadow`. **What changes in live:** approved
drafts can be sent with `python3 tools/review.py send`, from the mailbox the email arrived on,
and the quote file is written with `"shadow": false`. A person still approves every email.

## Guardrails and safety

**It never:**

- confirms, blocks or holds rooms in your PMS (it cannot write to it);
- sends anything without a person's approval, and nothing at all in shadow mode;
- offers a better price: a discount ask keeps the standard quote and goes to a person;
- lets the model write a price: the table and terms come from code, and a made-up amount is flagged;
- deletes, moves or marks mail as read.

**It asks a person when:** the block is above 40 rooms; the group takes more than 30% of what is
left on a night; the guest asks for a better price; a contract does not cover the stay; a rate or
room type is missing; the extract is not sure (under 0.80); the guest wrote in a language outside
`hotel.languages`; or a reply to a quote accepts, declines or asks. Under 5 rooms goes back.

**Data handling.** Card numbers and IBANs are masked on the way in. Attachments are saved to
`data/attachments/` with owner-only permissions and never opened. Everything lives on your
machine in `data/`. `retention_days` in `config/hotel.yaml` and `handoff.retention_days` in
`config/agent.yaml` set how long things stay. For GDPR, you are the controller and this agent a
tool you run: see `docs/safety.md`.

**Telling guests it is AI.** For guest-facing text under the EU AI Act, Article 50, say so. Put this
line in `knowledge/signature.md` (the example already has it), in your own language:

> This reply was prepared with AI assistance and checked by our team.

Full guardrails: `docs/safety.md`.

## Sub-agents in this repo

None. Inbox Groups AI is a single agent with one loop (`workflows/10-group-quote.md`). It has no
coach layer: you read your team's edits yourself with `make report` and `python3 tools/review.py show`.
The other agents of the pack are separate repos (see [About](#about)).

## Customising

**Prices and rules** are data, not code. Change them in `knowledge/`:

| To change | Edit |
|---|---|
| Group discount by size of block | `size_bands` in `knowledge/group-pricing.yaml` |
| A high season with no discount | `season_overrides` in the same file |
| The lowest rate per room type | `floor_per_room_night` in the same file |
| Tax rate and its label | `tax_pct` and `tax_label` in the same file |
| Meal prices and minimum guests | `knowledge/fnb-packages.yaml` |
| A corporate contract | a row in `knowledge/contracts.csv` |
| Deposit terms | the header and text of `knowledge/group-terms.md` |
| Release, attrition, option days | `groups:` in `config/agent.yaml` |
| When a person must decide | `min_rooms`, `max_auto_rooms`, `max_share_of_available`, `extract_confidence` in `config/agent.yaml` |

**Wording.** The model's three prompts are plain markdown you can edit: `prompts/gate.md`,
`prompts/extract.md` and `prompts/reply.md`. Their JSON schemas are in `prompts/schemas/`.
Keep the rule in `prompts/reply.md` that the model never writes a price: the table is printed by code.

**Tone and facts.** `knowledge/property.md` and `knowledge/faq.md` are what the model may state
as fact. `knowledge/signature.md` is added to every outgoing email.

**Adding a language.** The model drafts in the guest's language when it is in `hotel.languages`.
The fixed words in the quote (table headings, terms) are in `LABELS` in `tools/quotes.py` for
English and Spanish. To add French, copy the `en` block, translate it, and add `fr` to
`hotel.languages`. A language outside `hotel.languages` is drafted in your default language and goes
to a person.

**More room types.** Use your PMS ids in `data/imports/rooms.csv`, in `floor_per_room_night` and in
`knowledge/contracts.csv`. The extract prompt is told the ids at run time.

**Your own PMS or revenue data.** The rates come through the PMS adapter. To read your system
directly, ask Claude to follow `docs/integrations.md` (section "Implement your own").

## Troubleshooting and FAQ

The table in `workflows/99-troubleshooting.md` has the common problems. The short version:

- `make demo` fails: run `make setup` again and read the last lines it prints.
- `make doctor` lists what is missing and how to fix each item. It exits 1 on a fresh clone: that is expected until `.env` and your knowledge files are in place.
- The run stops with exit code 3: it is waiting for an `interactive` answer. See `CLAUDE.md`.
- Every request needs a person with "no rate for ...": `data/imports/rates.csv` does not cover those dates.

**Why was this request skipped?** `python3 tools/review.py show <id>` lists the events. The reason is
one of: auto mail, our own mailbox, a newsletter, the gate said it is not a group request, or it
was handed back for being under 5 rooms.

**Why did my contract rate not apply?** The sender's email domain or company name must match a row,
the room type id must match, and the whole stay must be inside the dates. Otherwise the group rate
is used and a person is asked.

**Can it send on its own?** No. Every guest email is a draft that a person approves. A setting
that would change that is refused.

**Does it hold rooms?** No. It never writes to your PMS. The quote says the rooms are not held
until the group confirms in writing.

**What if a group wants meeting rooms?** The draft covers rooms and meals, and adds a note for
your events desk. Meeting space is not priced here.

**What does it do with attachments?** It saves them to `data/attachments/<id>/` and lists the file
names in the draft notes. A person reads them. It does not open them.

## Measuring the benefit

The promise is a priced quote ready for approval the same day the request lands. Measure it on
your own data. Before you start, write down how long a group quote takes today and how many
requests are answered the same day. Then use:

```bash
make report
python3 tools/review.py quotes
```

| What | Where | What it tells you |
|---|---|---|
| Group requests and quotes drafted | `make report` | how much the agent carried |
| Median time from email to draft | `make report` | speed to a ready quote |
| Edited before approval (edit rate) | `make report` | how far the rules and wording are from your team's |
| Waiting on a person | `make report` | how often a block is large, tight or negotiated |
| Quote status: replied, accepted, declined | `python3 tools/review.py quotes` | what happens after the quote |

`tools/report.py` counts what is in your database. It does not estimate revenue. The business case
and its caveats are in `docs/benefits.md`.

## About

Built by [TH1](https://th1.ai). Licence: MIT, see `LICENSE`. Want it set up and run for you?
Get in touch through [th1.ai](https://th1.ai).

### Other agents in the pack

This repo is part of the Inbox Engine pack: 1 router and 8 agents that share one handoff folder
(contract inbox-handoff/1, implemented in `tools/handoff.py`). Each repo also works on its own.

| Repo | Job |
|---|---|
| [inbox-router-ai](https://github.com/th1-ai/inbox-router-ai) | reads every mailbox and hands each email to the right agent |
| [inbox-enquiry-ai](https://github.com/th1-ai/inbox-enquiry-ai) | answers rate and availability emails with a priced quote draft |
| [inbox-events-ai](https://github.com/th1-ai/inbox-events-ai) | drafts wedding and meeting proposals |
| [inbox-changes-ai](https://github.com/th1-ai/inbox-changes-ai) | date changes, cancellations and small booking edits, policy checked first |
| [inbox-ota-ai](https://github.com/th1-ai/inbox-ota-ai) | matches Booking.com and Expedia notification emails to the PMS |
| [inbox-concierge-ai](https://github.com/th1-ai/inbox-concierge-ai) | pre-arrival requests: transfers, tables, special occasions |
| [inbox-follow-up-ai](https://github.com/th1-ai/inbox-follow-up-ai) | follows up quotes nobody answered, on day 2 and day 5 |
| [inbox-invoices-ai](https://github.com/th1-ai/inbox-invoices-ai) | routes supplier bills to accounts |

**How they connect.** Clone the repos side by side in one parent folder, so that
inbox-router-ai, inbox-enquiry-ai and the others sit next to each other. They all default to the
same shared folder, inbox-handoff next to them (`handoff.dir` in `config/agent.yaml`), which the
router creates with its own handoff-init step. The router writes work there and each agent takes its
own share. When the router is not running, an agent falls back to its own intake (`intake.mode: auto`).

**Changelog.** 0.1.0: first release.
