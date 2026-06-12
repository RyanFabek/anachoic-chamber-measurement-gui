import pyvisa
import datetime
import time
import csv
import pandas as pd
import io
import re
import math
from datetime import datetime as _dt
 
 
# =============================================================================
# Configuration (used by the standalone __main__ block only)
# =============================================================================
FIELDFOX_IP   = "169.254.193.238"
VISA_RESOURCE = f"TCPIP0::{FIELDFOX_IP}::inst0::INSTR"
BUFFER_SIZE   = 640000
TIMEOUT_MS    = 10000
DEVICE_DIR    = '"[INTERNAL]:\\RecordPlayback\\CS"'
TARGET_FILE   = '"TempAutoSave.csv"'
 
 
# =============================================================================
# Post-save settle delay — the FieldFox does NOT raise *OPC after
# :MMEMory:STORe:DLOG, so this fixed sleep is the only thing standing
# between the save command and the download attempt. Bump this up if you
# see "FieldFox did not produce file" errors or truncated CSV downloads.
# =============================================================================
POST_SAVE_SLEEP_S = 45     # change to 90.0 (or whatever you need)
 
 
# =============================================================================
# Output CSV schema (matches sweep_controller.py)
# =============================================================================
 
CSV_HEADER = [
    "Timestamp",
    "Angle_deg",
    "Freq_MHz",
    "SMU_Power_dBm",
    "SMU_Channel",
    "Channel",
    "SRM_Value_Vm",
    "Noise_Flag",
    "Freq_Min_Hz",
    "Freq_Max_Hz",
    "RBW_Hz",
    "FPL_Power_dBm",
]
 
 
# =============================================================================
# Unit conversion helper (used only when antenna correction is OFF)
# =============================================================================
 
def dbm_to_vm(power_dbm: float, antenna_factor_db_per_m: float = 0.0,
              impedance_ohms: float = 50.0) -> float:
    """
    Convert FieldFox channel power in dBm to E-field strength in V/m.
 
    Use this only when the FieldFox antenna correction is DISABLED and you
    have an external AF table. With the AIRA-6000-EXT enabled in the
    instrument, the data log is already in V/m and no Python-side
    conversion is needed.
    """
    p_w = 10.0 ** ((power_dbm - 30.0) / 10.0)
    v_rms = math.sqrt(p_w * impedance_ohms)
    e_vm = v_rms * (10.0 ** (antenna_factor_db_per_m / 20.0))
    return e_vm
 
 
# =============================================================================
# CSV parsing helpers (shared by both the class and the standalone script)
# =============================================================================
 
def _find_parameter_header(csv_string: str) -> int:
    """
    Locate the row index of the FieldFox 'Parameter,' header line.
 
    Raises ValueError if input is empty or no 'Parameter,' header is found.
    """
    if not csv_string or not csv_string.strip():
        raise ValueError(
            "FieldFox returned an empty CSV. The recording most likely "
            "produced no data — check that auto-save (DLOG:FILE:ASAVe) is "
            "OFF and that at least one full sweep completed before STOP."
        )
 
    lines = csv_string.strip().split('\n')
    for i, line in enumerate(lines):
        if line.startswith('Parameter,'):
            return i
 
    preview = '\n'.join(lines[:10])
    raise ValueError(
        "No 'Parameter,' header row found in FieldFox CSV — file appears "
        "incomplete. First 10 lines:\n"
        f"{preview}"
    )
 
 
def _detect_power_unit(df: pd.DataFrame) -> str:
    """
    Inspect a parsed FieldFox DataFrame and return which unit the
    'Channel Power Live' rows are recorded in: 'V/m', 'dBm', or '' if absent.
    """
    params = df['Parameter'].astype(str)
    if params.str.contains(r'Channel Power Live \(V/m\)', na=False).any():
        return 'V/m'
    if params.str.contains(r'Channel Power Live \(dBm\)', na=False).any():
        return 'dBm'
    return ''
 
 
def _discover_channel_numbers(df_indexed: pd.DataFrame) -> list:
    """Return a sorted list of channel numbers found in the Parameter index."""
    channel_nums = set()
    for param in df_indexed.index:
        m = re.match(r'^(\d+)-', str(param))
        if m:
            channel_nums.add(int(m.group(1)))
    return sorted(channel_nums)
 
 
def extract_channel_power(csv_string: str) -> pd.DataFrame:
    """
    Parses raw FieldFox Channel Scanner / EMFList CSV data and extracts the
    'Channel Power Live' values for each channel and sweep into a
    long-format DataFrame. Useful for quick interactive analysis.
 
    For the sweep_controller output schema, see parse_all_sweeps() instead.
    """
    print("  Extracting Channel Power Live data...")
 
    header_idx = _find_parameter_header(csv_string)
 
    df = pd.read_csv(io.StringIO(csv_string), skiprows=header_idx)
    df = df.loc[:, ~df.columns.str.contains('^Unnamed')]
 
    unit = _detect_power_unit(df)
 
    if unit == '':
        print("  WARNING: no 'Channel Power Live' rows matched.")
        print(f"  Columns seen: {list(df.columns)}")
        unique_params = df['Parameter'].dropna().astype(str).unique()
        print(f"  First 30 unique Parameter values from the file:")
        for p in unique_params[:30]:
            print(f"    {p!r}")
        return pd.DataFrame(
            columns=['Channel_Number', 'Sweep_Number', 'Channel_Power_VM']
        )
 
    if unit == 'dBm':
        print(
            "  WARNING: FieldFox data is in dBm, not V/m. Antenna "
            "correction was likely DISABLED for this recording."
        )
        value_col = 'Channel_Power_dBm'
        pattern = r'Channel Power Live \(dBm\)'
    else:
        value_col = 'Channel_Power_VM'
        pattern = r'Channel Power Live \(V/m\)'
 
    mask = df['Parameter'].astype(str).str.contains(pattern, na=False, regex=True)
    df_filtered = df[mask].copy()
 
    df_filtered['Channel_Number'] = (
        df_filtered['Parameter'].str.extract(r'^(\d+)').astype(int)
    )
 
    sweep_columns = [col for col in df_filtered.columns if 'Sweep' in col]
 
    df_melted = df_filtered.melt(
        id_vars=['Channel_Number'],
        value_vars=sweep_columns,
        var_name='Sweep_String',
        value_name=value_col,
    )
 
    df_melted['Sweep_Number'] = (
        df_melted['Sweep_String'].str.extract(r'(\d+)').astype(int)
    )
 
    df_final = df_melted[['Channel_Number', 'Sweep_Number', value_col]]
    df_final = df_final.sort_values(
        by=['Channel_Number', 'Sweep_Number']
    ).reset_index(drop=True)
 
    return df_final
 
 
def parse_all_sweeps(csv_string: str) -> list:
    """
    Parse all sweeps from a FieldFox EMFList CSV.
 
    Returns a list of dicts, one per sweep:
        {
            "timestamp": datetime,
            "channels": [
                {"channel", "power_vm", "power_dbm", "unit",
                 "noise_flag", "rbw_hz", "freq_min_hz", "freq_max_hz"},
                ...
            ]
        }
    Empty list if no parseable sweeps are present.
    """
    try:
        header_idx = _find_parameter_header(csv_string)
    except ValueError as e:
        print(f"[FieldFox] parse_all_sweeps: {e}")
        return []
 
    df = pd.read_csv(io.StringIO(csv_string), skiprows=header_idx)
    df = df.loc[:, ~df.columns.str.contains('^Unnamed')]
 
    unit = _detect_power_unit(df)
    if unit == '':
        print("[FieldFox] parse_all_sweeps: no 'Channel Power Live' rows.")
        return []
 
    sweep_cols = [c for c in df.columns if c.startswith('Sweep')]
    if not sweep_cols:
        print("[FieldFox] parse_all_sweeps: no Sweep columns.")
        return []
 
    if unit == 'dBm':
        print(
            "[FieldFox] WARNING: data is in dBm. SRM_Value_Vm will be empty. "
            "Enable the antenna profile (e.g. AIRA-6000-EXT) on the FieldFox."
        )
 
    power_label = f"Channel Power Live ({unit})"
 
    df_indexed = df.set_index('Parameter')
    channel_nums = _discover_channel_numbers(df_indexed)
 
    def _safe_float(key, sc, default=0.0):
        if key not in df_indexed.index:
            return default
        v = df_indexed.loc[key, sc]
        try:
            return float(v) if not pd.isna(v) else default
        except (TypeError, ValueError):
            return default
 
    sweeps = []
    for sc in sweep_cols:
        try:
            d_val = df_indexed.loc['Date', sc] if 'Date' in df_indexed.index else None
            t_val = df_indexed.loc['Time', sc] if 'Time' in df_indexed.index else None
            if d_val is None or t_val is None or pd.isna(d_val) or pd.isna(t_val):
                continue
            sweep_ts = _dt.strptime(f"{d_val} {t_val}", "%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
 
        channels = []
        for ch_num in channel_nums:
            try:
                power_key = f"{ch_num}-{power_label}"
                if power_key not in df_indexed.index:
                    continue
 
                power_val = df_indexed.loc[power_key, sc]
                if pd.isna(power_val):
                    continue
 
                channels.append({
                    "channel"    : str(ch_num),
                    "power_vm"   : float(power_val) if unit == 'V/m' else None,
                    "power_dbm"  : float(power_val) if unit == 'dBm' else None,
                    "unit"       : unit,
                    "noise_flag" : "UNCHECKED",
                    "rbw_hz"     : _safe_float(f"{ch_num}-Resolution BW (Hz)", sc),
                    "freq_min_hz": _safe_float(f"{ch_num}-Start Frequency (Hz)", sc),
                    "freq_max_hz": _safe_float(f"{ch_num}-Stop Frequency (Hz)", sc),
                })
            except Exception:
                continue
 
        if channels:
            sweeps.append({"timestamp": sweep_ts, "channels": channels})
 
    print(f"[FieldFox] parse_all_sweeps: {len(sweeps)} sweeps parsed.")
    return sweeps
 
 
def _parse_csv_to_srm_schema(csv_string: str) -> list:
    """
    Legacy per-step parser. Returns measurements from the LATEST sweep only.
    Kept for backward compatibility with the per-step capture_measurements() path.
    """
    header_idx = _find_parameter_header(csv_string)
 
    df = pd.read_csv(io.StringIO(csv_string), skiprows=header_idx)
    df = df.loc[:, ~df.columns.str.contains('^Unnamed')]
 
    sweep_cols = [c for c in df.columns if c.startswith('Sweep')]
    if not sweep_cols:
        raise ValueError(
            "FieldFox CSV has a Parameter header but no Sweep columns — "
            "no completed sweeps were recorded."
        )
    latest_sweep = sweep_cols[-1]
 
    unit = _detect_power_unit(df)
    if unit == '':
        raise ValueError(
            "FieldFox CSV has no 'Channel Power Live' rows — no usable "
            "channel data."
        )
 
    if unit == 'dBm':
        print(
            "[FieldFox] WARNING: data is in dBm. Antenna correction was "
            "likely disabled. 'power_vm' will be None for all channels."
        )
        power_label = "Channel Power Live (dBm)"
    else:
        power_label = "Channel Power Live (V/m)"
 
    df = df.set_index('Parameter')
    channel_nums = _discover_channel_numbers(df)
 
    measurements = []
    for ch_num in channel_nums:
        try:
            def _get(metric):
                key = f"{ch_num}-{metric}"
                return df.loc[key, latest_sweep] if key in df.index else None
 
            power_live = _get(power_label)
            if power_live is None or pd.isna(power_live):
                continue
 
            freq_min = _get("Start Frequency (Hz)")
            freq_max = _get("Stop Frequency (Hz)")
            rbw      = _get("Resolution BW (Hz)")
 
            measurements.append({
                "channel"    : str(ch_num),
                "power_vm"   : float(power_live) if unit == 'V/m' else None,
                "power_dbm"  : float(power_live) if unit == 'dBm' else None,
                "unit"       : unit,
                "noise_flag" : "UNCHECKED",
                "rbw_hz"     : float(rbw)      if rbw      is not None else 0.0,
                "freq_min_hz": float(freq_min)  if freq_min is not None else 0.0,
                "freq_max_hz": float(freq_max)  if freq_max is not None else 0.0,
            })
        except Exception:
            continue
 
    return measurements
 
 
# =============================================================================
# FieldFoxChannelScanner — instrument class used by sweep_controller.py
# =============================================================================
 
class FieldFoxChannelScanner:
    """
    Keysight FieldFox Channel Scanner / EMFList driver.
 
    Supports per-step capture (capture_measurements) and per-angle
    continuous capture (start_continuous_recording / stop_recording_and_fetch).
    sweep_controller uses the continuous-capture API.
 
    The post-save fixed delay is the only gate between :MMEMory:STORe:DLOG
    and the file download. It is instance-scoped via the post_save_sleep_s
    constructor argument; when that is None the module-level
    POST_SAVE_SLEEP_S constant applies (legacy behavior). Increase it if
    you see truncated downloads or "file did not appear" errors.
    """
 
    def __init__(
        self,
        ip_addr:        str,
        timeout_ms:     int   = 10_000,
        buffer_size:    int   = 640_000,
        device_dir:     str   = '"[INTERNAL]:\\RecordPlayback\\CS"',
        target_file:    str   = '"TempAutoSave.csv"',
        capture_wait_s: float = 5.0,
        post_save_sleep_s: "float | None" = None,
    ):
        self.ip_addr        = ip_addr
        self.timeout_ms     = timeout_ms
        self.buffer_size    = buffer_size
        self.device_dir     = device_dir
        self.target_file    = target_file
        self.capture_wait_s = capture_wait_s
        self.name           = "FieldFox"

        # Instance-scoped post-save settle delay. None (the default) falls
        # back to the module-level POST_SAVE_SLEEP_S at call time, preserving
        # the legacy single-instrument behavior. Passing a value here makes
        # the delay private to this instance, so two concurrently configured
        # scanners with different delays can no longer race on the global.
        self.post_save_sleep_s = (
            None if post_save_sleep_s is None else float(post_save_sleep_s))
 
        self._resource_string = f"TCPIP0::{ip_addr}::inst0::INSTR"
        self._rm   = None
        self._inst = None
        self._recording = False

    def _post_save_delay_s(self) -> float:
        """The effective post-save settle delay for THIS instance."""
        if self.post_save_sleep_s is not None:
            return self.post_save_sleep_s
        return POST_SAVE_SLEEP_S
 
    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------
 
    def connect(self):
        """Open a VISA session and verify identity."""
        self._rm   = pyvisa.ResourceManager()
        self._inst = self._rm.open_resource(self._resource_string)
        self._inst.timeout    = self.timeout_ms
        self._inst.chunk_size = self.buffer_size
        self._inst.clear()
 
        idn = self._inst.query("*IDN?").strip()
        print(f"[{self.name}] Connected: {idn}")
 
    def disconnect(self):
        """Close the VISA session. If recording is still active, stop it first."""
        if self._recording:
            try:
                self._inst.write(':DLOGging:RECord:STOP')
                self._inst.query("*OPC?")
            except Exception:
                pass
            self._recording = False
 
        if self._inst:
            try:
                self._inst.close()
            except Exception:
                pass
        if self._rm:
            try:
                self._rm.close()
            except Exception:
                pass
        print(f"[{self.name}] Disconnected.")
 
    # ------------------------------------------------------------------
    # Per-angle continuous-recording API
    # ------------------------------------------------------------------
 
    def start_continuous_recording(self):
        """
        Begin FieldFox data-log recording, leaving it running until
        stop_recording_and_fetch() is called.
        """
        if self._recording:
            raise RuntimeError(
                "start_continuous_recording: recording is already in "
                "progress. Call stop_recording_and_fetch() first."
            )
 
        self._inst.write(':DLOGging:FILE:ASAVe OFF')
        self._inst.write(':DLOGging:FILE:TYPe CSV')
        self._inst.write(':DLOGging:RECord:STARt')
        self._inst.query("*OPC?")
        self._recording = True
        print(f"[{self.name}] Continuous recording started.")
 
    def stop_recording_to_device(self, filename: str) -> str:
        """
        Stop the running data log and save it on the FieldFox under the
        given filename. Does NOT download the file over VISA and does NOT
        delete it — the file is left on the instrument for the user to
        retrieve manually (USB stick, web UI, etc.) after the run.
 
        This avoids the fragile POST_SAVE_SLEEP_S workaround needed by
        stop_recording_and_fetch(): we don't have to wait for the save
        to complete before reading it back because we never read it back.
 
        Parameters
        ----------
        filename : str
            Bare filename including extension, e.g. "sweep_20260513_a045.csv".
            Quoting and the device directory prefix are handled here. The
            file is written into self.device_dir.
 
        Returns
        -------
        str
            The full on-device path that was used in the STORe command,
            e.g. '"[INTERNAL]:\\\\RecordPlayback\\\\CS\\\\sweep_..._a045.csv"'.
            Useful for logging.
 
        Must be preceded by start_continuous_recording().
        """
        if not self._recording:
            raise RuntimeError(
                "stop_recording_to_device called without a prior "
                "start_continuous_recording."
            )
 
        # Sanitize: strip any quotes the caller may have wrapped the name in,
        # and reject path separators (the filename must be bare).
        bare = filename.strip().strip('"').strip("'")
        if "\\" in bare or "/" in bare:
            self._recording = False
            raise ValueError(
                f"filename must be a bare filename, not a path: {filename!r}"
            )
        if not bare:
            self._recording = False
            raise ValueError("filename is empty after stripping quotes.")
 
        # Build the on-device path inside self.device_dir. self.device_dir is
        # already quoted, e.g. '"[INTERNAL]:\\RecordPlayback\\CS"', so strip
        # the surrounding quotes, join with a backslash, and re-quote.
        dir_unquoted = self.device_dir.strip().strip('"')
        full_path = f'"{dir_unquoted}\\{bare}"'
 
        # Stop the recording first.
        self._inst.write(':DLOGging:RECord:STOP')
        self._inst.query("*OPC?")
 
        # Save under the per-angle filename. We deliberately do NOT wait for
        # the save to complete, do NOT verify the catalog, do NOT download,
        # and do NOT delete. The file stays on the device.
        self._inst.write(f':MMEMory:STORe:DLOG {full_path}')

        delay_s = self._post_save_delay_s()
        print(f"[{self.name}] Waiting {delay_s} s for save to complete …")
        time.sleep(delay_s)
 
        self._recording = False
        print(f"[{self.name}] Recording stopped — saved on device as {full_path}")
        return full_path
 
    def stop_recording_and_fetch(self) -> str:
        """
        Stop the running data log, save to internal storage, wait
        POST_SAVE_SLEEP_S for the save to complete, download the CSV over
        VISA, delete the temp file, and return the raw CSV.
 
        Must be preceded by start_continuous_recording().
        """
        if not self._recording:
            raise RuntimeError(
                "stop_recording_and_fetch called without a prior "
                "start_continuous_recording."
            )
 
        self._inst.write(':DLOGging:RECord:STOP')
        self._inst.query("*OPC?")
        self._inst.write(f':MMEMory:STORe:DLOG {self.target_file}')
        #self._inst.query("*OPC?")   # returns ~immediately, doesn't guarantee save complete
 
        # ---- Fixed wait for save to complete -----------------------------
        # The FieldFox does NOT raise *OPC for STORe:DLOG. This delay is
        # how we hope the save is done before we try to read it. Tune via
        # the post_save_sleep_s constructor argument (instance-scoped), or
        # POST_SAVE_SLEEP_S at the top of this module (legacy fallback).
        delay_s = self._post_save_delay_s()
        print(f"[{self.name}] Waiting {delay_s} s for save to complete …")
        time.sleep(delay_s)
        # ------------------------------------------------------------------
 
        # Verify the save actually produced a file
        self._inst.write(f'MMEMory:CDIRectory {self.device_dir}')
        catalog = self._inst.query('MMEMory:CATalog?').strip()
        fname = self.target_file.strip('"')
        if fname not in catalog:
            self._recording = False
            raise RuntimeError(
                f"FieldFox did not produce file {fname} after save. "
                f"Catalog: {catalog}"
            )
 
        raw_bytes = self._inst.query_binary_values(
            f"MMEMory:DATA? {self.target_file}",
            datatype='B', container=bytearray,
        )
        csv_content = raw_bytes.decode('utf-8', errors='replace')
 
        # Clean up device
        self._inst.write(f'MMEMory:DELete {self.target_file}')
        self._inst.query("*OPC?")
 
        self._recording = False
        print(f"[{self.name}] Recording stopped — {len(csv_content):,} chars downloaded.")
        return csv_content
 
    # ------------------------------------------------------------------
    # Per-step capture API (legacy — kept for standalone diagnostic use)
    # ------------------------------------------------------------------
 
    def capture_measurements(self) -> list:
        """
        Per-step capture: record for capture_wait_s seconds, save, download,
        parse the latest sweep, return per-channel measurements.
 
        sweep_controller no longer uses this path. Kept for diagnostic use.
        """
        try:
            self.start_continuous_recording()
            print(f"[{self.name}] Recording for {self.capture_wait_s} s …")
            time.sleep(self.capture_wait_s)
 
            csv_content = self.stop_recording_and_fetch()
 
            try:
                measurements = _parse_csv_to_srm_schema(csv_content)
            except ValueError as parse_err:
                print(f"[{self.name}] CSV parse failed: {parse_err}")
                print(
                    f"[{self.name}] CSV length: {len(csv_content)} chars. "
                    f"Preview:\n{csv_content[:500]}"
                )
                return []
 
            print(f"[{self.name}] Captured {len(measurements)} channel measurements.")
            return measurements
 
        except Exception as e:
            print(f"[{self.name}] capture_measurements failed: {e}")
            self._recording = False
            return []
 
 
# =============================================================================
# Standalone functions (kept from original — used only when running directly)
# =============================================================================
 
def connect(resource_string: str) -> pyvisa.resources.Resource:
    """Open a VISA Session"""
    rm   = pyvisa.ResourceManager()
    inst = rm.open_resource(resource_string)
    inst.timeout    = TIMEOUT_MS
    inst.chunk_size = BUFFER_SIZE
    inst.clear()
    return inst
 
 
def configure_and_start_logging(inst) -> None:
    """Configure the instrument for explicit-save data logging, then start recording."""
    inst.write(':DLOGging:FILE:ASAVe OFF')
    inst.write(':DLOGging:FILE:TYPe CSV')
    print("Start Recording...")
    inst.write(':DLOGging:RECord:STARt')
    inst.query("*OPC?")
 
 
def stop_logging(inst, filepath: str) -> None:
    """Stop recording, save the data log, verify it landed on disk."""
    print("Stop Recording and finalizing file on device")
    inst.write(':DLOGging:RECord:STOP')
    inst.query("*OPC?")
    inst.write(f':MMEMory:STORe:DLOG {filepath}')
    #inst.query("*OPC?")
    print("Saving File to FieldFox...")
    time.sleep(POST_SAVE_SLEEP_S)
 
    inst.write(f'MMEMory:CDIRectory {DEVICE_DIR}')
    catalog = inst.query('MMEMory:CATalog?').strip()
    fname = filepath.strip('"')
    if fname not in catalog:
        raise RuntimeError(
            f"Save did not produce file {filepath}. Catalog: {catalog}"
        )
    print(f"Save verified. Catalog entry present for {fname}.")
 
 
def download_csv_data(inst) -> str:
    """Download the saved CSV file from the FieldFox."""
    inst.write(f'MMEMory:CDIRectory {DEVICE_DIR}')
    catalog = inst.query('MMEMory:CATalog?')
    print(f'File found in directory: {catalog}')
    command  = f"MMEMory:DATA? {TARGET_FILE}"
    raw_bytes = inst.query_binary_values(command, datatype='B', container=bytearray)
    return raw_bytes.decode('utf-8', errors='replace')
 
 
def cleanup_device_file(inst, filepath: str) -> None:
    """Delete the temp log file from internal storage"""
    print(f"Cleaning up device, deleting: {filepath}")
    inst.write(f'MMEMory:DELete {filepath}')
    inst.query("*OPC?")
 
 
def preview_csv_for_diagnostics(csv_content: str) -> None:
    """Print a diagnostic preview of the FieldFox CSV."""
    print(f"--- CSV length: {len(csv_content)} chars ---")
    lines = csv_content.split('\n')
 
    print("First 5 preamble lines:")
    for line in lines[:5]:
        print(f"  {line[:200]}")
 
    for i, line in enumerate(lines):
        if line.startswith('Parameter,'):
            print(f"\nParameter row (line {i}):")
            print(f"  {line[:400]}")
            print("First 5 data rows:")
            for dl in lines[i + 1:i + 6]:
                print(f"  {dl[:200]}")
            break
    else:
        print("\nNo 'Parameter,' header row found in CSV.")
    print("--- end preview ---")
 
 
# =============================================================================
# Standalone entry point
# =============================================================================
 
if __name__ == "__main__":
    print("Connecting to FieldFox")
    inst = connect(VISA_RESOURCE)
 
    idn = inst.query("*IDN?").strip()
    print(f"Connected: {idn}")
 
    configure_and_start_logging(inst)
 
    input("\n [RECORDING ACTIVE] - Press ENTER to stop recording...")
 
    stop_logging(inst, TARGET_FILE)
    time.sleep(2)
 
    csv_content = download_csv_data(inst)
 
    preview_csv_for_diagnostics(csv_content)
 
    cleanup_device_file(inst, TARGET_FILE)
 
    sweeps = parse_all_sweeps(csv_content)
    print(f"\nParsed {len(sweeps)} sweeps.")
    if sweeps:
        print(f"First sweep timestamp: {sweeps[0]['timestamp']}")
        print(f"Last sweep timestamp:  {sweeps[-1]['timestamp']}")
        print(f"Channels per sweep:    {len(sweeps[0]['channels'])}")
        if len(sweeps) >= 2:
            dt_s = (sweeps[1]['timestamp'] - sweeps[0]['timestamp']).total_seconds()
            print(f"Approx sweep period:   {dt_s:.1f} s (between sweep 1 and 2)")
 
    inst.close()
    print("Connection Closed")