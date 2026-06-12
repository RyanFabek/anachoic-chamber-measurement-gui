"""
fpl1000.py
----------
R&S FPL1000 Spectrum / Signal Analyser instrument class.
 
Communicates over TCP/IP using SCPI commands via pyvisa.
 
Intended use in sweep_controller.py: configure a zero-span or channel-power
measurement centred on the SMU carrier frequency and return the measured
transmit power (dBm) at each sweep step.
 
Dependencies:
    pip install pyvisa pyvisa-py
"""
 
import logging
import socket
import time
 
try:
    import pyvisa
except ImportError:
    raise ImportError("pyvisa is not installed. Run:  pip install pyvisa pyvisa-py")
 
 
log = logging.getLogger(__name__)
 
 
class FPL1000:
    """
    R&S FPL1000 Spectrum / Signal Analyser.
 
    Parameters
    ----------
    ip_addr    : str   IP address of the instrument (e.g. '192.168.2.76').
    port       : int   VISA socket port. Default 5025 (standard R&S).
    timeout_ms : int   VISA read/write timeout in milliseconds. Default 10000.
 
    Measurement modes
    -----------------
    Two modes are supported, selected via measure_tx_power():
 
    CHANNEL POWER  (mode='chpwr', default)
        Uses the built-in channel-power measurement (CALC:MARK:FUNC:POW).
        More accurate for modulated signals.  Requires a configured channel
        bandwidth (ch_bw_hz).
 
    MARKER PEAK  (mode='marker')
        Places a peak-search marker and reads its level.  Fast and simple;
        suitable for CW carriers.
 
    Example
    -------
        fpl = FPL1000(ip_addr='192.168.2.76')
        fpl.connect()
        fpl.configure(center_mhz=900.0, span_mhz=10.0, ref_level_dbm=10.0,
                      rbw_khz=100.0, ch_bw_hz=200e3)
        power = fpl.measure_tx_power(mode='chpwr')
        fpl.disconnect()
    """
 
    def __init__(self, ip_addr: str, port: int = 5025, timeout_ms: int = 10_000):
        self.ip_addr    = ip_addr
        self.port       = port
        self.timeout_ms = timeout_ms
        self.name       = "FPL1000"
        self._resource_string = f"TCPIP0::{ip_addr}::{port}::SOCKET"
        self._rm  = None
        self._res = None
 
    # -----------------------------------------------------------------------
    # Connection management
    # -----------------------------------------------------------------------
 
    def is_reachable(self) -> bool:
        """Return True if the instrument responds to a TCP connection attempt."""
        try:
            with socket.create_connection((self.ip_addr, self.port), timeout=3.0):
                return True
        except OSError:
            return False
 
    def connect(self):
        """Open a VISA session and verify the instrument identity."""
        if not self.is_reachable():
            raise ConnectionError(
                f"[{self.name}] Instrument at {self.ip_addr}:{self.port} "
                f"is not reachable.")
 
        self._rm  = pyvisa.ResourceManager()
        self._res = self._rm.open_resource(self._resource_string)
        self._res.timeout          = self.timeout_ms
        self._res.read_termination  = "\n"
        self._res.write_termination = "\n"
 
        idn = self._res.query("*IDN?").strip()
        log.info(f"[{self.name}] Connected: {idn}")
 
    def disconnect(self):
        """Close the VISA session."""
        if self._res:
            try:
                self._res.close()
            except Exception:
                pass
        if self._rm:
            try:
                self._rm.close()
            except Exception:
                pass
        log.info(f"[{self.name}] Disconnected.")
 
    # -----------------------------------------------------------------------
    # Low-level helpers
    # -----------------------------------------------------------------------
 
    def write(self, cmd: str):
        """Send a SCPI command with no response expected."""
        log.debug(f"[{self.name}] WRITE: {cmd}")
        self._res.write(cmd)
 
    def query(self, cmd: str) -> str:
        """Send a SCPI command and return the stripped response string."""
        log.debug(f"[{self.name}] QUERY: {cmd}")
        return self._res.query(cmd).strip()
 
    def wait_complete(self):
        """Block until all pending instrument operations are done (*OPC?)."""
        self.query("*OPC?")
 
    # -----------------------------------------------------------------------
    # Instrument setup
    # -----------------------------------------------------------------------
 
    def reset(self):
        """Send *RST to return the instrument to its default state."""
        self.write("*RST")
        self.wait_complete()
        log.info(f"[{self.name}] Instrument reset.")
 
    def set_mode_spectrum(self):
        """Switch to Spectrum Analyser mode."""
        self.write("INST:SEL SAN")
        self.wait_complete()
        log.info(f"[{self.name}] Mode: Spectrum Analyser.")
 
    def set_continuous_sweep(self, enabled: bool = True):
        """Enable or disable continuous sweep (INIT:CONT)."""
        val = "ON" if enabled else "OFF"
        self.write(f"INIT:CONT {val}")
 
    def configure(self, center_mhz: float, span_mhz: float,
                  ref_level_dbm: float = 10.0,
                  rbw_khz: float = 100.0,
                  vbw_khz: float = 0.0,
                  ch_bw_hz: float = 200e3,
                  sweep_time_ms: float = 0.0):
        """
        Apply a complete frequency / amplitude configuration in one call.
 
        Parameters
        ----------
        center_mhz    : Centre frequency in MHz.
        span_mhz      : Frequency span in MHz.  Use 0 for zero-span.
        ref_level_dbm : Reference level in dBm (top of display). Default 10 dBm.
        rbw_khz       : Resolution bandwidth in kHz.  0 = auto.
        vbw_khz       : Video bandwidth in kHz.  0 = auto (coupled to RBW).
        ch_bw_hz      : Channel bandwidth in Hz used for channel-power
                        measurement.  Default 200 kHz.
        sweep_time_ms : Sweep time in ms.  0 = auto.
        """
        self.write(f":SENS:FREQ:CENT {center_mhz * 1e6:.0f}")
        self.write(f":SENS:FREQ:SPAN {span_mhz  * 1e6:.0f}")
 
        # Switch off attenuation 
        self.write("INP:ATT:AUTO OFF")
        self.write("INP:ATT 0")
 
        if rbw_khz > 0:
            self.write(f":SENS:BAND:RES {rbw_khz * 1e3:.0f}")
        else:
            self.write(":SENS:BAND:RES:AUTO ON")
 
        if vbw_khz > 0:
            self.write(f":SENS:BAND:VID {vbw_khz * 1e3:.0f}")
        else:
            self.write(":SENS:BAND:VID:AUTO ON")
 
        if sweep_time_ms > 0:
            self.write(f":SENS:SWE:TIME {sweep_time_ms * 1e-3:.6f}")
        else:
            self.write(":SENS:SWE:TIME:AUTO ON")
 
        # Store channel BW for use in measure_tx_power(mode='chpwr')
        self._ch_bw_hz = ch_bw_hz
        self.write(f":SENS:POW:ACH:BWID:CHAN {ch_bw_hz:.0f}")
 
 
        self.write("CALC:MARK:FUNC:POW:SEL CPOW")
        self.write("CALC:MARK:FUNC:POW:STAT ON")
 
        self.wait_complete()
        log.info(f"[{self.name}] Configured: centre={center_mhz} MHz, "
                 f"span={span_mhz} MHz, RL={ref_level_dbm} dBm, "
                 f"RBW={rbw_khz} kHz, ch_bw={ch_bw_hz/1e3:.1f} kHz")
 
    def set_center_freq(self, center_mhz: float):
        """Update only the centre frequency (MHz) without changing other settings."""
        self.write(f":SENS:FREQ:CENT {center_mhz * 1e6:.0f}")
        self.wait_complete()
        log.debug(f"[{self.name}] Centre frequency → {center_mhz} MHz")
 
    # -----------------------------------------------------------------------
    # Measurement
    # -----------------------------------------------------------------------
 
    def trigger_single_sweep(self):
        """Arm and execute a single sweep, then wait for it to complete."""
        self.write("INIT:CONT OFF")
        self.write("INIT:IMM")
        self.wait_complete()
 
    def measure_tx_power(self, mode: str = "chpwr") -> float:
        """
        Trigger a single sweep and return the measured transmit power in dBm.
 
        Parameters
        ----------
        mode : str
            'chpwr'  — Channel-power measurement (CALC:MARK:FUNC:POW:RES?).
                       More accurate for modulated signals. Requires configure()
                       to have been called first with a valid ch_bw_hz.
            'marker' — Peak marker readout (CALC:MARK:Y?).
                       Fast; best suited to CW carriers.
 
        Returns
        -------
        float  Measured power in dBm.
        """
        self.trigger_single_sweep()
        mode = mode.lower().strip()
 
        if mode == "chpwr":
            # Enable channel-power measurement and read result
            result = float(self.query("CALC:MARK:FUNC:POW:RES? CPOW"))
 
        elif mode == "marker":
            # Place marker 1 at the peak and read its level
            self.write("CALC:MARK1:STAT ON")
            self.write("CALC:MARK1:MAX")
            result = float(self.query("CALC:MARK1:Y?"))
 
        else:
            raise ValueError(f"[{self.name}] Unknown measure mode '{mode}'. "
                             f"Use 'chpwr' or 'marker'.")
 
        log.debug(f"[{self.name}] Measured TX power ({mode}): {result:.3f} dBm")
        return result
 
    def get_peak_marker(self) -> tuple:
        """
        Place a peak-search marker and return (frequency_hz, level_dbm).
 
        Returns
        -------
        (float, float)  :  (frequency in Hz, amplitude in dBm)
        """
        self.trigger_single_sweep()
        self.write("CALC:MARK1:STAT ON")
        self.write("CALC:MARK1:MAX")
        freq = float(self.query("CALC:MARK1:X?"))
        lvl  = float(self.query("CALC:MARK1:Y?"))
        log.debug(f"[{self.name}] Peak marker: {freq/1e6:.3f} MHz, {lvl:.3f} dBm")
        return freq, lvl
 
    # -----------------------------------------------------------------------
    # Utility
    # -----------------------------------------------------------------------
 
    def get_errors(self) -> str:
        """Query and return the instrument error queue."""
        return self.query(":SYST:ERR?")