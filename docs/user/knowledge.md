# Knowledge

A knowledge item is a reviewed statement that later tasks may use. It repeats a claim, names the evidence the claim rests on, and carries a scope, a series and a class. A task is served an item only while the item is active and everything below it is still in order. The item never replaces verification: each answer is still checked against the evidence itself. [Services](../../src/eaief/services/knowledge/__init__.py)

Construct `Knowledge(enforcement, rules)` for the lifecycle, `KnowledgeUse(enforcement, rules)` for use, `Holds`, `KnowledgeFlags` and `FeedbackIntake`. The engine offers feedback as `engine.feedback`.

## States and what each means for use

| State | A task is served it | What can follow |
|---|---|---|
| `raw`, `candidate` | No | Review for `verified`, rejection or withdrawal |
| `verified` | No | Review for `accepted`, rejection or withdrawal |
| `accepted` | No | Publication, or withdrawal |
| `active` | Yes, if every check at use passes | Replacement, quarantine or revocation |
| `superseded` | No. The slot serves its successor | Revocation |
| `quarantined`, `revoked`, `rejected` | No | It does not return to use. Propose a new item |

One slot, a scope with a series, holds at most one active item. Publishing into an occupied slot needs `replaces` with the exact active revision. The old and the new item change state in one transaction, so a reader sees one or the other.

Each use checks the state, the validity period, the caller's permit, the evidence with its source, open notices, and every item below this one. A refusal gives no content. A reviewer reads any revision with `Knowledge.read` and the permit `knowledge.read`.

## Classes and the promotion policy

`KnowledgeRules` is configuration data. Start from [the example](../development/knowledge-policy.json). For each class set, per stage:

- `roles` and `quorum`: who may review and how many must agree.
- `exclude`: who may not, from `author`, `verified` and `accepted`. This keeps the duties apart.
- `require_assessment`: whether the review has to name an assessment of the claim.
- `on_supersession`: what happens to an item of this class when something it rests on is replaced. `flag` keeps it in use and opens a review flag. `quarantine` stops it.

A class that the rules do not name is refused. A changed class rule takes effect at the next use. The gate of a task that already used an item does not apply the class rules again.

A review names the content digest it was made for, and a vote for other content is refused. Only people count: a reviewer must be a principal of kind `human` with one of the roles, now and at the promotion. A vote stops counting when its voter loses the role or access to the evidence.

A record supports a claim only if it carries every subject of the claim. If a claim cites several records, this holds for each of them: remove a citation about fewer subjects, or split the claim. Whether the record says what the claim says is for the reviewers to decide, and for the check of each answer.

## Feedback and what an agent may propose

Send `SubmitFeedback` for a task or a delivered result to `engine.feedback.submit`. A category is required. The text is stored as it came and shown to reviewers. Nothing in it is followed, and feedback changes no delivered result.

`Learning` takes in the feedback on finished tasks, in its own pass and under its own principal. With the default `LearningRules` it proposes nothing. With categories and predicates set, it proposes a candidate where feedback names exactly the evidence of a verified claim in the same answer. A person or an agent may propose too. A proposal always starts as a candidate, and an agent cannot review.

## Let a task use knowledge

Name the slots in the requirement profile's `knowledge` field. Whoever holds `admin.requirement.profile` decides which slots the tasks of a type read. A selector selects, and policy decides: each use also needs `knowledge.use` for the task's principal. An installation upgraded with its old policy uses no knowledge until it has that permit. [Both permits](policy.md)

Only a profile in force selects. An empty or refused slot adds nothing and the task goes on. The selection record says which, with a reason code.

## When an item is stopped

A revocation, a quarantine, a replacement, or the loss of evidence, record or source takes effect in its own transaction. From that commit no use is admitted, on any engine. The same transaction writes a notice that names what relied on the item.

| What relied on it | What happens |
|---|---|
| A context package | Invalid at once |
| An open task | Held. It is assessed again without the item before its next model call, tool call or delivery |
| A finished task | Stays as it is. The notice is closed |
| A delivered result | Unchanged, with an open flag for review |
| A result that was withheld | Keeps its link to the item, no flag |
| An item resting on it | Refused at use at once. The notice pass then quarantines it, or flags it as its class says, level by level |

`tasks.serve()` runs the notice pass every `NoticeSettings.interval_seconds`, 60 by default. A deployment that only calls `tasks.recover()` calls `tasks.notices.tick()` itself. In one local measurement on PostgreSQL 19, a pass over 1,000 notices waiting for an open task took about 6 seconds, and closing all 1,000 took 146 seconds. Each pass reads the open notices again, so finish or cancel tasks that nobody will continue.

To close a flag, look at the delivery and call `KnowledgeFlags.close` with an outcome. Closing records the review. It changes neither the delivery nor the item.

An item quarantined because its record was quarantined at the source does not come back when that record is released. Propose the item again and take it through its reviews.

## Holds and deletion

`Holds.place` keeps an item, its evidence and the stored record behind it from being removed. Give a reason and, if you want, an expiry. `Holds.release` ends it with a reason. `HoldExpiry` ends holds that are due, under the configured maintenance principal. Placing, releasing, expiring and each refused deletion are in the audit.

A hold is no permission to use. A held item can be revoked and is then never served. If the source itself removes a held record, the record is unreachable at once, and only `Holds.inspect` returns the preserved copy until the hold ends.

`DeleteKnowledge` takes an item out of use exactly as a revocation does, and a deletion record keeps the reason. A hold refuses it until the hold is released or has expired. Nothing is removed: the item's history, its reviews and the audit stay readable. The claim is a record of its own and stays as it is. So does the evidence: it is closed by a correction, by a withdrawal or by the deletion of its source record. Revoking the source does not close the evidence, but knowledge that rests on it can no longer be used. A `raw`, `candidate`, `verified`, `accepted`, `active` or `superseded` item is revoked and gets the record; a `quarantined`, `revoked` or `rejected` one gets the record only.

`Holds.delete_source` deletes a source record. From that commit no product read returns the record or a text derived from it, to any reader, including one with audit rights:

- searches, the catalogue, packages and knowledge that rest on it;
- the output of a model call whose package held it, and the raw answer;
- a delivered answer that cites it. An answer that cites only other evidence stays readable, with a flag if the task used an item resting on the deleted record;
- the reply of a tool whose plan was made from such a package.

These stay stored: record revisions, archived source bytes, model input and output, raw and delivered answers, plans and action parameters. A reader sees who did what and when, states, references, digests, lengths and dispositions. This makes the content unreachable. It is no secure erasure of the bytes. [Issue 101](https://github.com/FBAMBOO/eaief-product/issues/101)

## Put a copy back

The search index with its vectors, the catalogue, the latest gate, and stored package requests and comparisons are copies. They can be restored from an earlier state or rebuilt. Each read checks the live records as well, so a copy from before a revocation or deletion serves nothing that was stopped since.

After putting a copy back:

1. Put the index back together with its position in the catalogue. Without the position it misses newer records until `GovernedIndex.rebuild_from_store` has run.
2. Call `GovernedIndex.consume`, and `Catalogue.derive` for each source, until neither has anything left to do.
3. Register again each type binding that was added after the copy was taken.
4. Propose again any item whose evidence was derived after the copy was taken. That evidence gets new identifiers, and what rested on the old ones is refused.

If a source binding uses the `predecessor` field, an older catalogue can fail to catch up: a record that names evidence from after the copy stops each pass of that source. Nothing wrong is served. [Issue 135](https://github.com/FBAMBOO/eaief-product/issues/135)

These are not copies. Never put one of them back alone: the immutable records, the audit, the record heads with their deletion marks, notices, flags, holds, the knowledge slots (`knowledge_active`), and `context_item_texts`, whose rows also mark what was erased. Restore them only with the whole database.

- An older `context_item_texts` would make a model output readable again that a deletion had closed.
- From older knowledge slots nothing stopped is served, and every stop still works. But the current item of a series is not served either, and the series takes no new item until the whole database is restored. If a slot comes back empty, a new item can be published while the earlier one is still active. [Issue 134](https://github.com/FBAMBOO/eaief-product/issues/134)

## What is recorded

Every proposal, review, promotion, use, stop, deletion, hold and flag is in the tenant's audit chain with the principal, the time and the policy decision. Transitions name the reviews they rest on, and those that did not count.

Three kinds of refusal have an audit record of their own: a refusal by policy, a promotion without the reviews it needs, and a deletion under a hold. Any other refusal, such as a use refused by a knowledge check or a command that conflicts, leaves only the policy's permit in the audit. If a profile selected the item, the selection record names the reason.
