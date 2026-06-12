"""
Every block type executes correctly (awaiting executor agent).

Anchors: contracts/README.md "Block parameter reference" and "Canonical
data row". One focused test per block type, against tiny sequences.
"""

from __future__ import annotations

import pytest

from tests import support

pytestmark = support.requires_executor_and_mocks


def _run_blocks(mock_instruments, tmp_path, blocks):
    sequence = support.make_sequence(blocks)
    support.assert_valid(sequence, "sequence.schema.json")
    support.run_to_terminal(mock_instruments, sequence, tmp_path)
    return support.read_run(tmp_path)


SRC_CW = {"block_id": "b_cw", "type": "source.configure_cw",
          "params": {"freq_hz": 915000000.0, "power_dbm": -10.0}}
ANA_CFG = {"block_id": "b_cfg", "type": "analyzer.configure",
           "params": {"center_hz": 915000000.0, "span_hz": 10000000.0,
                      "rbw_hz": 100000.0, "ch_bw_hz": 200000.0,
                      "ref_level_dbm": 10.0}}
RF_ON = {"block_id": "b_on", "type": "source.rf_on", "params": {}}
RF_OFF = {"block_id": "b_off", "type": "source.rf_off", "params": {}}
MEASURE = {"block_id": "b_meas", "type": "measure.channel_power", "params": {}}


class TestSourceBlocks:
    def test_configure_cw(self, mock_instruments, tmp_path):
        run = _run_blocks(mock_instruments, tmp_path, [SRC_CW])
        assert run["status"] == "completed"
        assert mock_instruments["signal_source"].get_freq_hz() == 915000000.0
        assert mock_instruments["signal_source"].get_power_dbm() == -10.0

    def test_configure_am(self, mock_instruments, tmp_path):
        block = {"block_id": "b_am", "type": "source.configure_am",
                 "params": {"freq_hz": 433920000.0, "power_dbm": -25.0,
                            "depth_pct": 80.0, "mod_freq_hz": 1000.0}}
        run = _run_blocks(mock_instruments, tmp_path, [block])
        assert run["status"] == "completed"
        assert mock_instruments["signal_source"].get_freq_hz() == 433920000.0

    def test_rf_on_off_pair(self, mock_instruments, tmp_path):
        run = _run_blocks(mock_instruments, tmp_path, [SRC_CW, RF_ON, RF_OFF])
        assert run["status"] == "completed"
        assert mock_instruments["signal_source"].get_rf_state() is False
        events = support.read_events(tmp_path)
        rf_events = [e["payload"] for e in events if e["type"] == "rf_state"]
        assert {"role": "signal_source", "state": "on", "verified": True} in [
            {k: p[k] for k in ("role", "state", "verified")} for p in rf_events
        ]
        assert rf_events[-1]["state"] == "off"
        assert rf_events[-1]["verified"] is True


class TestAnalyzerBlocks:
    def test_analyzer_configure(self, mock_instruments, tmp_path):
        run = _run_blocks(mock_instruments, tmp_path, [ANA_CFG])
        assert run["status"] == "completed"
        analyzer = mock_instruments["point_analyzer"]
        assert analyzer.configured is True
        assert analyzer.center_hz == 915000000.0

    def test_analyzer_set_center(self, mock_instruments, tmp_path):
        block = {"block_id": "b_set", "type": "analyzer.set_center",
                 "params": {"center_hz": 921000000.0}}
        run = _run_blocks(mock_instruments, tmp_path, [ANA_CFG, block])
        assert run["status"] == "completed"
        assert mock_instruments["point_analyzer"].center_hz == 921000000.0


class TestMotionBlocks:
    def test_enable_axis_and_move_absolute(self, mock_instruments, tmp_path):
        blocks = [
            {"block_id": "b_en", "type": "motion.enable_axis",
             "params": {"axis": "az"}},
            {"block_id": "b_mv", "type": "motion.move_absolute",
             "params": {"axis": "az", "position_deg": 30.0}},
        ]
        run = _run_blocks(mock_instruments, tmp_path, blocks)
        assert run["status"] == "completed"
        # logical "az" maps to slot 1 via the bench profile axis_map
        assert mock_instruments["positioner"].get_position(1) == 30.0

    def test_set_slew_velocity(self, mock_instruments, tmp_path):
        blocks = [
            {"block_id": "b_en", "type": "motion.enable_axis",
             "params": {"axis": "az"}},
            {"block_id": "b_vel", "type": "motion.set_slew_velocity",
             "params": {"axis": "az", "deg_per_s": 5.0}},
        ]
        assert _run_blocks(mock_instruments, tmp_path, blocks)["status"] == "completed"


class TestFlowBlocks:
    def test_angle_loop_measures_each_angle(self, mock_instruments, short_sequence,
                                            tmp_path):
        support.run_to_terminal(mock_instruments, short_sequence, tmp_path)
        run = support.read_run(tmp_path)
        assert run["status"] == "completed"
        rows = support.read_data_rows(tmp_path)
        assert sorted(float(r["az_deg"]) for r in rows) == support.expected_angles(
            0.0, 20.0, 5.0
        )

    def test_freq_loop_explicit_list(self, mock_instruments, tmp_path):
        freqs = [900000000.0, 915000000.0, 930000000.0]
        loop = {"block_id": "b_floop", "type": "flow.freq_loop",
                "params": {"freqs_hz": freqs},
                "body": [dict(MEASURE)]}
        run = _run_blocks(mock_instruments, tmp_path,
                          [SRC_CW, ANA_CFG, RF_ON, loop, RF_OFF])
        assert run["status"] == "completed"
        rows = support.read_data_rows(tmp_path)
        assert sorted(float(r["freq_hz"]) for r in rows) == freqs

    def test_repeat_runs_body_count_times(self, mock_instruments, tmp_path):
        loop = {"block_id": "b_rep", "type": "flow.repeat",
                "params": {"count": 3},
                "body": [dict(MEASURE)]}
        run = _run_blocks(mock_instruments, tmp_path,
                          [SRC_CW, ANA_CFG, RF_ON, loop, RF_OFF])
        assert run["status"] == "completed"
        assert run["data_manifest"]["row_count"] == 3

    def test_wait_block_completes(self, mock_instruments, tmp_path):
        block = {"block_id": "b_wait", "type": "flow.wait",
                 "params": {"duration_s": 0.05}}
        assert _run_blocks(mock_instruments, tmp_path, [block])["status"] == "completed"


class TestMeasureBlocks:
    def test_channel_power_row_is_canonical(self, mock_instruments, tmp_path,
                                            event_validator):
        run = _run_blocks(mock_instruments, tmp_path,
                          [SRC_CW, ANA_CFG, RF_ON, dict(MEASURE), RF_OFF])
        assert run["status"] == "completed"
        events = support.read_events(tmp_path)
        points = [e for e in events if e["type"] == "point_measured"]
        assert len(points) == 1
        row = points[0]["payload"]["row"]
        assert row["unit"] == "dBm"
        assert row["value"] == -30.0  # deterministic mock default
        assert row["block_id"] == "b_meas"
        errors = list(event_validator.iter_errors(points[0]))
        assert not errors, [e.message for e in errors]

    def test_marker_peak_produces_row(self, mock_instruments, tmp_path):
        block = {"block_id": "b_pk", "type": "measure.marker_peak", "params": {}}
        run = _run_blocks(mock_instruments, tmp_path,
                          [SRC_CW, ANA_CFG, RF_ON, block, RF_OFF])
        assert run["status"] == "completed"
        rows = support.read_data_rows(tmp_path)
        assert len(rows) == 1
        assert rows[0]["unit"] == "dBm"

    def test_srm_read_emits_one_row_per_channel(self, mock_instruments, tmp_path):
        block = {"block_id": "b_srm", "type": "measure.srm_read", "params": {}}
        run = _run_blocks(mock_instruments, tmp_path, [block])
        assert run["status"] == "completed"
        expected = len(mock_instruments["safety_logger"].read_channels())
        rows = support.read_data_rows(tmp_path)
        assert len(rows) == expected
        for row in rows:
            assert row["channel"], "srm rows must carry the channel name"
            assert row["unit"] in ("V/m", "dBm")


class TestDataBlocks:
    def test_data_note_emits_log_event(self, mock_instruments, tmp_path):
        block = {"block_id": "b_note", "type": "data.note",
                 "params": {"text": "AUT serial 0042"}}
        run = _run_blocks(mock_instruments, tmp_path, [block])
        assert run["status"] == "completed"
        events = support.read_events(tmp_path)
        logs = [e for e in events if e["type"] == "log"]
        assert any("AUT serial 0042" in str(e["payload"]) for e in logs)

    def test_data_tag_completes(self, mock_instruments, tmp_path):
        block = {"block_id": "b_tag", "type": "data.tag",
                 "params": {"key": "pol", "value": "vertical"}}
        assert _run_blocks(mock_instruments, tmp_path, [block])["status"] == "completed"
