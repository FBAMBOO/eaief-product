# WP-14 mutation evidence

The mutations of 229.44. Each was made alone in a copy of the source, run, and
taken back byte for byte. The unchanged tests of the table passed after the
runs, 28 on SQLite and on PostgreSQL 19, and 29 on PostgreSQL 14, after the
test of rows 11, 23 and 41 had been split in two.

"Edits" counts the places changed. More than one means that a single change has
no effect because another check still refuses, so the row removes both. The last
three columns count the test cases that fail with the mutation.

| Row | Mutation | Edits | Test under `tests/` | SQLite | PostgreSQL 14 | PostgreSQL 19 |
|---:|---|---:|---|---:|---:|---:|
| 1 | An unreviewed item served as active | 2 | `integration/test_knowledge_use.py::test_only_the_active_revision_is_served_and_reviewers_read_the_rest` | 1 | 1 | 1 |
| 2 | A required review not demanded | 3 | `integration/test_knowledge_ordering.py::test_each_promotion_revisits_proofs_and_people` | 1 | 1 | 1 |
| 3 | The author accepted as verifier | 1 | `acceptance/test_s6_knowledge.py::test_each_promotion_needs_its_own_review` | 1 | 1 | 1 |
| 4 | A review for different content accepted | 2 | `acceptance/test_s6_knowledge.py::test_each_promotion_needs_its_own_review` | 1 | 1 | 1 |
| 5 | A record about other subjects accepted as support (244.5) | 1 | `acceptance/test_s6_knowledge.py::test_each_promotion_needs_its_own_review` | 1 | 1 | 1 |
| 6 | An ineligible reviewer accepted | 1 | `acceptance/test_s6_knowledge.py::test_each_promotion_needs_its_own_review` | 1 | 1 | 1 |
| 7 | A candidate returned by retrieval | 2 | `integration/test_knowledge_use.py::test_only_the_active_revision_is_served_and_reviewers_read_the_rest` | 1 | 1 | 1 |
| 8 | An agent allowed to publish | 1 | `acceptance/test_s6_knowledge.py::test_each_promotion_needs_its_own_review` | 1 | 1 | 1 |
| 9 | Two active revisions after publication | 1 | `integration/test_knowledge_ordering.py::test_publication_compares_slot_and_commits_both_moves` | 1 | 1 | 1 |
| 10 | No active revision during publication (slot released by the first half) | 1 | `integration/test_knowledge_ordering.py::test_publication_compares_slot_and_commits_both_moves` | 1 | 1 | 1 |
| 11 | The state check at use skipped | 1 | `acceptance/test_restored_copies.py::test_a_copy_put_back_serves_nothing_that_was_stopped_since` | 1 | 1 | 1 |
| 12 | The dependency not recorded: a task's use | 1 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[revocation]` | 1 | 1 | 1 |
| 13 | The dependency not recorded: a delivery | 1 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[revocation]` | 1 | 1 | 1 |
| 14 | The dependency not recorded: a package | 1 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[revocation]` | 1 | 1 | 1 |
| 15 | The dependency not recorded: a derived item | 2 | `integration/test_knowledge_derived.py::test_revoking_a_parent_quarantines_each_level_with_its_own_notice` | 1 | 1 | 1 |
| 16 | The notice written without tasks | 1 | `integration/test_knowledge_notices.py::test_each_stop_writes_one_notice_naming_every_recorded_dependant` | 1 | 1 | 1 |
| 17 | The notice written without derived items | 1 | `integration/test_knowledge_notices.py::test_each_stop_writes_one_notice_naming_every_recorded_dependant` | 1 | 1 | 1 |
| 18 | The notice written without deliveries | 1 | `integration/test_knowledge_flags.py::test_a_delivery_that_relied_on_a_stopped_item_is_flagged_and_closed` | 1 | 1 | 1 |
| 19 | The notice written without packages | 2 | `integration/test_knowledge_context.py::test_a_stopped_item_invalidates_every_package_built_on_it` | 2 | 2 | 2 |
| 20 | A purge skipped: packages at a stop | 1 | `integration/test_knowledge_context.py::test_a_stopped_item_invalidates_every_package_built_on_it` | 2 | 2 | 2 |
| 21 | A purge skipped: package texts at a deletion | 1 | `integration/test_knowledge_deletion.py::test_a_deleted_source_object_leaves_every_derived_result[request]` | 1 | 1 | 1 |
| 22 | A purge skipped: the catalogue's witness of a deleted object | 1 | `integration/test_knowledge_deletion.py::test_a_deleted_source_object_leaves_every_source_side_place[request]` | 1 | 1 | 1 |
| 23 | A purge skipped: the retrieval index | 3 | `acceptance/test_restored_copies.py::test_a_copy_put_back_serves_nothing_that_was_stopped_since` | 1 | 1 | 1 |
| 24 | The output of a call whose package item was erased returned | 1 | `integration/test_knowledge_deletion.py::test_a_deleted_source_object_leaves_no_model_output_readable[request]` | 1 | 1 | 1 |
| 25 | A purge skipped: the slot of a stopped item | 2 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[revocation]` | 1 | 1 | 1 |
| 26 | An open task continued on a revoked item | 2 | `integration/test_knowledge_tasks.py::test_a_stop_holds_the_model_call_and_the_delivery_until_reassessment` | 1 | 1 | 1 |
| 27 | An interrupted task resumed without re-evaluation | 1 | `acceptance/test_s6_knowledge.py::test_an_open_task_goes_on_without_the_stopped_item[before-the-pass]` | 1 | 1 | 1 |
| 28 | A delivered result not flagged | 1 | `integration/test_knowledge_flags.py::test_a_delivery_that_relied_on_a_stopped_item_is_flagged_and_closed` | 1 | 1 | 1 |
| 29 | A delivered answer altered by the flag | 1 | `integration/test_knowledge_flags.py::test_a_delivery_that_relied_on_a_stopped_item_is_flagged_and_closed` | 1 | 1 | 1 |
| 30 | A derived item left untouched | 1 | `integration/test_knowledge_derived.py::test_revoking_a_parent_quarantines_each_level_with_its_own_notice` | 1 | 1 | 1 |
| 31 | The pass applied twice with two effects | 3 | `integration/test_knowledge_derived.py::test_supersession_flags_or_quarantines_the_child_by_its_class` | 1 | 1 | 1 |
| 32 | The pass not resumed after a crash | 1 | `integration/test_knowledge_restart.py::test_a_killed_notice_pass_resumes_to_the_uninterrupted_outcome` | 2 | 2 | 2 |
| 33 | A use that overlaps a revocation let through | 2 | `integration/test_knowledge_notices.py::test_a_use_and_a_revocation_that_overlap_miss_neither_outcome` | 1 | none | none |
| 34 | A second engine serving from memory | 2 | `acceptance/test_s6_knowledge.py::test_an_open_task_goes_on_without_the_stopped_item[before-the-pass]` | 1 | 1 | 1 |
| 35 | Feedback changing a delivered result | 1 | `acceptance/test_s6_knowledge.py::test_feedback_becomes_knowledge_only_through_the_reviews` | 1 | 1 | 1 |
| 36 | RUN-21 holding up completion | 1 | `integration/test_knowledge_learning.py::test_terminal_step_schedules_learning_and_the_default_worker_changes_nothing` | 1 | 1 | 1 |
| 37 | The hold check skipped | 1 | `integration/test_knowledge_ordering.py::test_overlapping_holds_preserve_support_and_do_not_stop_revocation` | 1 | 1 | 1 |
| 38 | A released hold still blocking | 1 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[deletion]` | 1 | 1 | 1 |
| 39 | An expired hold still blocking | 1 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[deletion]` | 1 | 1 | 1 |
| 40 | A hold placed or released without an audit record | 2 | `acceptance/test_s6_knowledge.py::test_a_change_reaches_exactly_its_dependants[deletion]` | 1 | 1 | 1 |
| 41 | A restored copy serving a revoked item | 1 | `acceptance/test_restored_copies.py::test_a_copy_put_back_serves_nothing_that_was_stopped_since` | 1 | 1 | 1 |
| 42 | The other tenant's dependant touched | 2 | `acceptance/test_s6_knowledge.py::test_a_tenant_with_the_same_identifiers_is_never_touched` | 1 | none | none |
| 43 | The iterations of a run are counted to find a plan's package (314.3) | 1 | `integration/test_workflow_effects.py::test_a_reply_is_withheld_whichever_iteration_proposed_its_plan` | 3 | 3 | 3 |
| 44 | An item deleted under a hold (314.4) | 1 | `integration/test_knowledge_ordering.py::test_a_hold_refuses_a_deletion_until_it_ends` | 2 | 2 | 2 |
| 45 | A deleted item left in use (314.4) | 1 | `integration/test_knowledge_ordering.py::test_a_deletion_stops_an_item_exactly_as_a_revocation_does` | 1 | 1 | 1 |
| 46 | A deletion without its record (314.4) | 1 | `integration/test_knowledge_ordering.py::test_a_deletion_stops_an_item_exactly_as_a_revocation_does` | 1 | 1 | 1 |
| 47 | A stop refused when the slot names another item (314.5) | 1 | `integration/test_knowledge_ordering.py::test_a_stop_goes_through_whatever_the_slot_names` | 3 | 3 | 3 |
| 48 | The notice against a waiting task neither checked nor closed (314.6) | 2 | `acceptance/test_s6_knowledge.py::test_a_task_waiting_for_a_person_goes_on_without_the_stopped_item[revoked]` | 1 | 1 | 1 |

Rows that PostgreSQL does not let happen, shown from the code:

- **33.** A PostgreSQL reader of a tenant waits for the tenant's writer. The use
  therefore reads its slot after the revocation has committed, and finds it
  empty. On SQLite the reader sees the last commit, and only the check inside
  the use's own transaction refuses.
- **42.** The mutation drops the tenant from the update of a slot. Row-level
  security limits the statement to the bound tenant, so the other tenant's row
  is not reached. On SQLite the condition is the only guard.

Notes:

- **7.** Knowledge is not in the retrieval index. The slot is the only way an
  item reaches a task, so the row lets a proposal fill the slot.
- **10.** Publication is one transaction, so no reader can see the slot between
  the two moves. The row releases the slot in the first move, and the
  publication then fails.
- **27.** The worker dies and another engine goes on. A task that waits for a
  person is row 48.
- **48.** The check before each stage and the settling at RUN-05 are both off. The
  check alone has no effect here: the answer itself leads back to RUN-05. In the
  control case of the same test nothing is revoked, and it passes with the
  mutation.
- **43 to 48** were run on SQLite and on PostgreSQL 14 and 19 with the source and
  the tests of `e81cc44`, rows 45 and 46 again with those of `c56717c`. The
  unchanged tests passed afterwards on all three: the parts `knowledge-store`,
  `workflow-effects` and `knowledge-lifecycle` at `e81cc44`, and
  `knowledge-store` again at `c56717c`.
- **20 to 25.** The copies of 229.30. Two have no row. The latest gate needs six
  checks removed together before it serves a deleted record; that combination
  fails the test of row 23 on SQLite and on PostgreSQL 14 and 19. The stored
  comparison holds positions and no text.

What the mutations changed in the tests:

- Row 4 was not caught at first. The test had built the other content in a way
  that failed before the service saw it.
- Row 8 was not caught either. The agent voted, but another person asked for the
  promotion and was refused for that.
- Row 31 was not caught because no test ran a second pass over a flagged item.
- Row 34 was not caught by the test for restored copies, which opens a new
  reader for each read. The S6 test keeps one reader and catches it.
- Each refusal of a promotion is now checked by its message.
