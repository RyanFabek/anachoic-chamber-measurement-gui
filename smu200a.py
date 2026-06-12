"""
smu200a.py
----------
R&S SMU200A Signal Generator instrument class.
 
Communicates over TCP/IP using SCPI commands via pyvisa.
 
Dependencies:
    pip install pyvisa pyvisa-py
"""
 
import logging
import socket
 
try:
    import pyvisa
except ImportError:
    raise ImportError("pyvisa is not installed. Run:  pip install pyvisa pyvisa-py")
 
 
# ---------------------------------------------------------------------------
# Module-level logger (inherits from whatever the caller configures)
# ---------------------------------------------------------------------------
log = logging.getLogger(__name__)
 
 
# ---------------------------------------------------------------------------
# SMU200A
# ---------------------------------------------------------------------------
 
class SMU200A:
    """
    R&S SMU200A Vector Signal Generator.
 
    Parameters
    ----------
    ip_addr : str
        IP address of the instrument (e.g. '192.168.2.75').
    port : int
        VISA socket port. Default is 5025 (standard for R&S instruments).
    timeout_ms : int
        VISA read/write timeout in milliseconds. Default is 10000.
 
    Example
    -------
        smu = SMU200A(ip_addr='192.168.2.75')
        smu.connect()
        smu.config_am_signal(cf_mhz=1000, ampl_dbm=-10, depth_pct=80)
        smu.enable_rf_output()
        ...
        smu.disable_rf_output()
        smu.disconnect()
    """
 
    def __init__(self, ip_addr: str, port: int = 5025, timeout_ms: int = 10_000):
        self.ip_addr    = ip_addr
        self.port       = port
        self.timeout_ms = timeout_ms
        self.name       = "SMU200A"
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
                f"[{self.name}] Instrument at {self.ip_addr}:{self.port} is not reachable.")
 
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
        """Send a SCPI command and return the response string."""
        log.debug(f"[{self.name}] QUERY: {cmd}")
        return self._res.query(cmd).strip()
 
    # -----------------------------------------------------------------------
    # RF output
    # -----------------------------------------------------------------------
 
    def enable_rf_output(self):
        """Turn the RF output ON."""
        self.write(":OUTP1:STAT ON")
        log.info(f"[{self.name}] RF Output: ON")
 
    def disable_rf_output(self):
        """Turn the RF output OFF."""
        self.write(":OUTP1:STAT OFF")
        log.info(f"[{self.name}] RF Output: OFF")
 
    def get_rf_output_state(self) -> bool:
        """Return True if the RF output is currently ON."""
        resp = self.query(":OUTP1:STAT?")
        return resp.strip() in ("1", "ON")
 
    # -----------------------------------------------------------------------
    # Frequency and power
    # -----------------------------------------------------------------------
 
    def set_freq(self, freq_mhz: float):
        """Set the carrier frequency in MHz."""
        self.write(f":SOUR1:FREQ:CW {freq_mhz * 1e6:.0f}")
        log.info(f"[{self.name}] Frequency set: {freq_mhz} MHz")
 
    def get_freq(self) -> float:
        """Return the current carrier frequency in MHz."""
        return float(self.query(":SOUR1:FREQ:CW?")) / 1e6
 
    def set_power_level(self, ampl_dbm: float):
        """Set the output power level in dBm."""
        self.write(f":SOUR1:POW:POW {ampl_dbm:.2f}")
        log.info(f"[{self.name}] Power level set: {ampl_dbm} dBm")
 
    def get_power_level(self) -> float:
        """Return the current output power level in dBm."""
        return float(self.query(":SOUR1:POW:POW?"))
 
    # -----------------------------------------------------------------------
    # CW signal
    # -----------------------------------------------------------------------
 
    def config_cw_signal(self, cf_mhz: float, ampl_dbm: float):
        """
        Configure a continuous wave (CW) signal.
 
        Disables AM modulation, then sets frequency and power.
 
        Parameters
        ----------
        cf_mhz : float
            Carrier frequency in MHz.
        ampl_dbm : float
            Output power in dBm.
        """
        self.write(":SOUR1:AM:STAT OFF")
        self.set_freq(cf_mhz)
        self.set_power_level(ampl_dbm)
        log.info(f"[{self.name}] CW configured: {cf_mhz} MHz, {ampl_dbm} dBm")
 
    # -----------------------------------------------------------------------
    # AM signal
    # -----------------------------------------------------------------------
 
    def config_am_signal(self, cf_mhz: float, ampl_dbm: float,
                          depth_pct: float = 80.0, mod_freq_khz: float = 1.0):
        """
        Configure an amplitude-modulated (AM) signal using the internal LF source.
 
        Parameters
        ----------
        cf_mhz : float
            Carrier frequency in MHz.
        ampl_dbm : float
            Carrier power level in dBm.
        depth_pct : float
            AM modulation depth in percent (0–100). Default is 80%.
        mod_freq_khz : float
            Internal LF modulation frequency in kHz. Default is 1.0 kHz.
        """
        self.set_freq(cf_mhz)
        self.set_power_level(ampl_dbm)
        self.write(":SOUR1:AM:SOUR INT")
        self.write(f":SOUR1:AM:DEPT {depth_pct:.1f}")
        self.write(f":SOUR1:LFO:FREQ {mod_freq_khz * 1e3:.0f}")
        self.write(":SOUR1:AM:STAT ON")
        log.info(f"[{self.name}] AM configured: {cf_mhz} MHz, {ampl_dbm} dBm, "
                 f"depth={depth_pct}%, mod_freq={mod_freq_khz} kHz")
 
    def get_am_state(self) -> bool:
        """Return True if AM modulation is currently enabled."""
        resp = self.query(":SOUR1:AM:STAT?")
        return resp.strip() in ("1", "ON")
 
    def disable_am(self):
        """Disable AM modulation."""
        self.write(":SOUR1:AM:STAT OFF")
        log.info(f"[{self.name}] AM modulation: OFF")
 
    # -----------------------------------------------------------------------
    # Utility
    # -----------------------------------------------------------------------
 
    def reset(self):
        """Send *RST to return the instrument to its default state."""
        self.write("*RST")
        log.info(f"[{self.name}] Instrument reset (*RST).")
 
    def get_errors(self) -> str:
        """Query and return the instrument error queue."""
        return self.query(":SYST:ERR?")