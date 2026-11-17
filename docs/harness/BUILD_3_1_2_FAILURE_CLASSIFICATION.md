# Build 3.1.2 regression failures — current run

**27 errors, not fixed.** All arise during setup because the old `co` fixture constructs a coordinator without a restricted identity and invokes disabled runtime migration. That setup failure prevents the original assertions from running; changing the fixture alone would not restore the missing lifecycle, trusted launcher, verifier or reconciliation. Nine are cgroup/watchdog regressions and eighteen are durable lifecycle regressions. The 18 include tests of uncertainty, evidence/receipt handling, reconciliation, actual Chromium demo, cancellation, restart and invalid transitions. See the full log for traces.

- `tests/test_cgroup_gate.py::test_real_cgroup_expiry_database_gate_and_readonly_quarantine`
- `tests/test_cgroup_gate.py::test_supervisor_death_after_kill_before_db_record_recovered_independently`
- `tests/test_cgroup_gate.py::test_identity_reuse_and_mismatched_evidence_fail_closed`
- `tests/test_cgroup_gate.py::test_staged_mock_result_survives_restart_and_requires_empty_boundary`
- `tests/test_cgroup_gate.py::test_coordinator_cannot_forge_termination_or_impersonate_verifier`
- `tests/test_cgroup_gate.py::test_durable_watchdog_discovers_lease_and_recovers_after_process_restart`
- `tests/test_cgroup_gate.py::test_watchdog_keeps_lock_if_verifier_unavailable`
- `tests/test_cgroup_gate.py::test_watchdog_changed_identity_does_not_kill_or_release`
- `tests/test_cgroup_gate.py::test_two_watchdogs_compete_to_finalize_staged_unknown`
- `tests/test_durable_execution.py::test_expired_before_start_reassigns_and_fences_stale`
- `tests/test_durable_execution.py::test_expired_after_effect_is_durable_unknown_and_blocks_mutation`
- `tests/test_durable_execution.py::test_unverified_result_missing_receipt_and_wrong_receipt_fail_closed`
- `tests/test_durable_execution.py::test_valid_receipt_confirms_only_after_separate_read_and_prevents_repeat`
- `tests/test_durable_execution.py::test_worker_signature_digest_sequence_lease_and_replay`
- `tests/test_durable_execution.py::test_parent_account_and_browser_action_evidence_binding`
- `tests/test_durable_execution.py::test_reconciliation_interruption_is_reclaimable`
- `tests/test_durable_execution.py::test_account_lock_across_processes`
- `tests/test_durable_execution.py::test_nonfinal_write_reconciles_with_correct_read_only_operation`
- `tests/test_durable_execution.py::test_changed_approval_command_and_revoke_after_claim`
- `tests/test_durable_execution.py::test_missing_receipt_never_means_not_performed`
- `tests/test_durable_execution.py::test_process_death_after_effect_barrier_recovers_unknown`
- `tests/test_durable_execution.py::test_observation_payload_cannot_persist_arbitrary_data`
- `tests/test_durable_execution.py::test_full_durable_demo_uses_real_chromium_and_mock_portal`
- `tests/test_durable_execution.py::test_worker_cancellation_before_and_after_effect`
- `tests/test_durable_execution.py::test_interrupted_reconciliation_can_be_cancelled_and_released`
- `tests/test_durable_execution.py::test_startup_performs_recovery_on_expired_effect`
- `tests/test_durable_execution.py::test_invalid_transition_and_unknown_operation_fail_closed`
