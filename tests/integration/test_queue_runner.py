"""
QueueRunner: queue of 3 items, second fails, policy=halt
(awaiting ui agent — ui/queue_runner.py is the UI agent's deliverable, C-08).

NOTE for the ui agent handoff: these tests assume the natural reading of
queue.schema.json — QueueRunner consumes a queue document, runs items in
order through single-run executors, applies policy.on_failure, and
persists statuses back to the document. The constructor/driver API below
(QueueRunner(queue_doc, ...) + run_all()) is the tests agent's assumption
and must be reconciled when ui/queue_runner.py lands; flag any mismatch to
the lead session rather than bending the schema.
"""

from __future__ import annotations

import pytest

from tests import support

pytestmark = [support.requires_queue_runner, support.requires_executor_and_mocks]


def _queue_doc(sequences):
    return {
        "schema_version": 1,
        "policy": {
            "on_failure": "halt",
            "park_between_runs": False,
            "preflight_between_runs": True,
        },
        "items": [
            {
                "item_id": f"qi_{i:03d}",
                "label": f"item {i}",
                "status": "queued",
                "sequence": seq,
                "bench_profile": support.mock_profile(),
                "run_id": None,
                "enqueued_at": "2026-06-11T00:00:00Z",
            }
            for i, seq in enumerate(sequences, start=1)
        ],
    }


class TestQueueHaltPolicy:
    def test_three_items_second_fails_policy_halt(self, tmp_path):
        from ui.queue_runner import QueueRunner

        good = support.angle_cut_sequence()
        # second item fails pre-flight deterministically: rf_on never paired
        bad = support.angle_cut_sequence(include_rf_off=False)
        queue_doc = _queue_doc([good, bad, support.angle_cut_sequence()])
        support.assert_valid(queue_doc, "queue.schema.json")

        runner = QueueRunner(queue_doc, runs_dir=tmp_path)
        runner.run_all()

        statuses = [item["status"] for item in queue_doc["items"]]
        assert statuses[0] == "done"
        assert statuses[1] == "failed"
        assert statuses[2] == "queued", (
            "policy=halt must stop the queue, not run the third item"
        )

        # the document must still be schema-valid after the runner mutates it
        support.assert_valid(queue_doc, "queue.schema.json")

        # completed item links to its run record
        assert queue_doc["items"][0]["run_id"], "done item must carry run_id"

    def test_queue_runner_never_runs_two_at_once(self, tmp_path):
        # C-08: the executor stays single-run; the QueueRunner feeds it one
        # item at a time. With halt policy and an instant failure on item 1,
        # nothing downstream may have started.
        from ui.queue_runner import QueueRunner

        bad = support.angle_cut_sequence(include_rf_off=False)
        queue_doc = _queue_doc([bad, support.angle_cut_sequence()])
        runner = QueueRunner(queue_doc, runs_dir=tmp_path)
        runner.run_all()

        assert queue_doc["items"][0]["status"] == "failed"
        assert queue_doc["items"][1]["status"] == "queued"
        assert queue_doc["items"][1]["run_id"] is None
