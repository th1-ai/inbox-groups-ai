# Workflow: work the review queue

Objective: your sales team reads each draft, fixes it if needed, and approves or rejects it.
Every guest email is a draft that a person approves. There is no setting that changes this.

## Steps

1. **See what is waiting.**
   ```bash
   make review
   python3 tools/review.py list --status needs_human
   ```
2. **Read one.** `python3 tools/review.py show <id>` prints the reasons a person must decide,
   then the draft, the quote number and the event trail with the price formulas.
3. **Decide.**
   ```bash
   python3 tools/review.py approve <id>
   python3 tools/review.py edit <id> --body-file better.txt --note "why you changed it"
   python3 tools/review.py reject <id> --reason "wrong room type"
   ```
   An item with no draft (an acceptance, a missing date) must be answered by a person: write
   the reply to a file and use `edit`. `approve` refuses an empty draft.
4. **What happens next.**
   - **Shadow mode (default):** the decision is recorded and nothing is sent. The approval
     writes `quotes/<quote_id>.json` in the handoff folder with `"shadow": true`, so a
     follow-up agent can rehearse. The done file for the email is rewritten with the
     decision.
   - **Live mode:** `python3 tools/review.py send` sends approved and edited drafts from the
     mailbox the email arrived on, threaded to the guest's message, with `knowledge/signature.md`.
     After the send the quote file is written (not shadow) and the thread is registered.
5. **Edits teach the agent.** The before and after of every edit is stored. Read them in
   `data/agent.db` (`learnings`) when you want to adjust `prompts/reply.md`.
6. **See every quote.** `python3 tools/review.py quotes`.

## Edge cases

- A send that the guard blocks keeps its approval. It is not a failure.
- `python3 tools/review.py retry <id>` re-queues a failed send. Only a person can do this.
- Drafts nobody touches stay in the queue. `python3 tools/review.py stale` retires them at go-live.
