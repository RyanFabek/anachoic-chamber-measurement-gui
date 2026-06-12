"""
ELE-IPC Position Controller Python Interface
Provides remote control of NSI-MI ELE-IPC positioners via SCPI over TCP/IP
 
Based on ELE-IPC Manual PN 716347 Rev J
Author: Ryan
 
Corrections vs. original (Rev J cross-reference):
  - ACTI:AXISX:MOTI:TYPE now uses integer values (0-4), not strings (POSI/JOG/VELO/INDE)
  - ACTI:AXISX:MOTI:ENAB takes no argument; it is an imperative trigger, not a toggle
  - ACTI:AXISX:ENAB now uses integer 1/0 instead of ON/OFF
  - ACTI:AXISX:MOTI:POSI now includes required <direction> argument (P/N/A)
  - ACTI:AXISX:MOTI:INDE now includes required <direction> and <velocity> arguments
  - set_velocity() corrected to CONF:AXISX:SERVo:SLEWvelocity (CONF:MOTI:VELO does not exist)
  - set_acceleration() / set_deceleration() removed; not present in Rev J CONF command table
  - wait_motion_complete() keep-alive consolidated into the *STB? poll (no separate SYST:NOP)
  - stop() corrected to ACTI:AXISX:MOTI:STOP (per-axis); global STOP command removed
"""
 
import socket
import time
from typing import Optional, Tuple, List
import logging
 
logger = logging.getLogger(__name__)
 
 
class ELEIPCController:
    """Control interface for ELE-IPC Position Controller via SCPI over TCP/IP"""
 
    # SCPI Terminators
    CMD_TERMINATOR = '\n'
    RESP_TERMINATOR = '\n'
 
    # Connection parameters
    DEFAULT_PORT = 850
    DEFAULT_TIMEOUT = 5.0
    BUFFER_SIZE = 4096
 
    # Status byte bit definitions (from *STB? response)
    STATUS_MOTION_IN_PROGRESS = 0x02   # Bit 1
    STATUS_MOTION_COMPLETE    = 0x04   # Bit 2
    STATUS_TRIGGER_EVENT      = 0x08   # Bit 3
    STATUS_ERROR_PENDING      = 0x10   # Bit 4
 
    # Axis status word bit definitions (from ACTI:AXISX:STAT? response, §5.3.2.5)
    AXIS_STAT_INSTALLED      = 0x0001  # Bit 0
    AXIS_STAT_HOME_SWITCH    = 0x0002  # Bit 1
    AXIS_STAT_REV_LIMIT      = 0x0004  # Bit 2
    AXIS_STAT_FWD_LIMIT      = 0x0008  # Bit 3
    AXIS_STAT_AMP_FAULT      = 0x0010  # Bit 4
    AXIS_STAT_ENABLED        = 0x0020  # Bit 5
    AXIS_STAT_OVERSPEED      = 0x0040  # Bit 6
    AXIS_STAT_IN_MOTION      = 0x0080  # Bit 7
    AXIS_STAT_ACTIVE         = 0x0100  # Bit 8
    AXIS_STAT_INDEXED        = 0x0200  # Bit 9
    AXIS_STAT_TRIGGERING     = 0x0400  # Bit 10
    AXIS_STAT_CORRECTION_MAP = 0x0800  # Bit 11
    AXIS_STAT_ESTOP          = 0x1000  # Bit 12
    AXIS_STAT_IS_VIRTUAL     = 0x2000  # Bit 13
    AXIS_STAT_VIRT_PLANNING  = 0x4000  # Bit 14
    AXIS_STAT_VIRT_PLANNED   = 0x8000  # Bit 15
 
    # Motion type integer codes for ACTI:AXISX:MOTI:TYPE (§5.3.2.5)
    MOTI_TYPE_POSITION = 0
    MOTI_TYPE_JOG      = 1
    MOTI_TYPE_VELOCITY = 2
    MOTI_TYPE_INDEX    = 3
    MOTI_TYPE_TORQUE   = 4
 
    # Direction mnemonics used by MOTI:POSI and MOTI:INDE
    DIR_FORWARD = "P"   # forward / up / more positive
    DIR_REVERSE = "N"   # reverse / down / more negative
    DIR_AUTO    = "A"   # ELE-IPC chooses shortest path
 
    def __init__(self, ip_address: str = "192.168.10.130",
                 port: int = DEFAULT_PORT,
                 timeout: float = DEFAULT_TIMEOUT):
        """
        Initialize ELE-IPC controller.
 
        Args:
            ip_address: IP address of ELE-IPC (default: 192.168.10.130)
            port:       TCP port number (default: 850)
            timeout:    Socket timeout in seconds (default: 5.0)
        """
        self.ip_address = ip_address
        self.port = port
        self.timeout = timeout
        self.socket: Optional[socket.socket] = None
        self.connected = False
 
    # ============================================================
    # Connection Management
    # ============================================================
 
    def connect(self) -> bool:
        """
        Establish TCP connection to ELE-IPC.
 
        Returns:
            True if connection successful, False otherwise.
        """
        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.settimeout(self.timeout)
            self.socket.connect((self.ip_address, self.port))
            self.connected = True
            logger.info(f"Connected to ELE-IPC at {self.ip_address}:{self.port}")
 
            idn = self.query("*IDN?")
            logger.info(f"Device ID: {idn}")
            return True
 
        except Exception as e:
            logger.error(f"Connection failed: {e}")
            self.connected = False
            return False
 
    def disconnect(self):
        """Close TCP connection."""
        if self.socket:
            try:
                self.socket.close()
                logger.info("Disconnected from ELE-IPC")
            except Exception as e:
                logger.error(f"Disconnect error: {e}")
            finally:
                self.connected = False
                self.socket = None
 
    # ============================================================
    # Low-level SCPI I/O
    # ============================================================
 
    def write(self, command: str):
        """
        Send a SCPI command to the ELE-IPC.
 
        Args:
            command: SCPI command string (terminator appended automatically).
        """
        if not self.connected or not self.socket:
            raise ConnectionError("Not connected to ELE-IPC")
        try:
            cmd_bytes = (command + self.CMD_TERMINATOR).encode('ascii')
            self.socket.sendall(cmd_bytes)
            logger.debug(f"Sent: {command}")
        except Exception as e:
            logger.error(f"Write error: {e}")
            raise
 
    def read(self) -> str:
        """
        Read a response from the ELE-IPC.
 
        Returns:
            Response string with leading/trailing whitespace stripped.
        """
        if not self.connected or not self.socket:
            raise ConnectionError("Not connected to ELE-IPC")
        try:
            response = self.socket.recv(self.BUFFER_SIZE).decode('ascii').strip()
            logger.debug(f"Received: {response}")
            return response
        except Exception as e:
            logger.error(f"Read error: {e}")
            raise
 
    def query(self, command: str) -> str:
        """
        Send a SCPI query and return the response.
 
        Args:
            command: SCPI query string.
 
        Returns:
            Response string.
        """
        self.write(command)
        return self.read()
 
    # ============================================================
    # System Commands
    # ============================================================
 
    def get_identity(self) -> str:
        """Return the device identification string (*IDN?)."""
        return self.query("*IDN?")
 
    def clear_status(self):
        """Clear the output queue and error queue (*CLS)."""
        self.write("*CLS")
 
    def get_status(self) -> int:
        """
        Read the unit status byte (*STB?).
 
        Also serves as the required keep-alive during motion — the manual
        requires a command to be sent at least every 3 seconds while a
        motion is in progress, otherwise the motion will stop.
 
        Returns:
            Status byte as an integer.
        """
        response = self.query("*STB?")
        return int(response)
 
    def check_errors(self) -> List[str]:
        """
        Drain the error queue and return all pending error strings.
 
        Returns:
            List of error message strings (empty list if no errors).
        """
        errors = []
        status = self.get_status()
 
        if status & self.STATUS_ERROR_PENDING:
            while True:
                error = self.query("SYST:ERRO?")
                if error.startswith("0"):   # "0,No error"
                    break
                errors.append(error)
 
        return errors
 
    def get_axis_list(self) -> str:
        """
        Return the list of axes present in the unit (SYST:LIST?).
 
        The response indicates each axis slot number and whether the axis
        is simultaneous or sequential.
        """
        return self.query("SYST:LIST?")
 
    def abort(self):
        """Emergency stop — immediately halt all motion (*ABOR)."""
        self.write("*ABOR")
        logger.warning("ABORT command issued")
 
    def stop_axis(self, axis: int):
        """
        Gracefully stop a single axis, allowing servo deceleration to take
        effect (ACTI:AXISX:MOTI:STOP).
 
        Args:
            axis: Axis slot number (1–12).
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:STOP")
        logger.info(f"STOP issued for axis {axis}")
 
    def wait_motion_complete(self, poll_interval: float = 0.1,
                             timeout: float = 60.0) -> bool:
        """
        Poll *STB? until motion is complete or timeout is reached.
 
        The *STB? query doubles as the keep-alive required by the manual
        (a command must reach the ELE-IPC at least every 3 seconds during
        motion or the motion will be halted).  At the default 100 ms poll
        interval this is well within the 3-second window.
 
        Args:
            poll_interval: Seconds between status polls (default 0.1 s).
            timeout:       Maximum wait time in seconds (default 60 s).
 
        Returns:
            True if motion completed within timeout, False if timed out.
        """
        start_time = time.time()
 
        while (time.time() - start_time) < timeout:
            status = self.get_status()
 
            if status & self.STATUS_MOTION_COMPLETE:
                logger.info("Motion complete (MOTION_COMPLETE bit set)")
                return True
 
            if not (status & self.STATUS_MOTION_IN_PROGRESS):
                logger.info("Motion complete (MOTION_IN_PROGRESS bit clear)")
                return True
 
            time.sleep(poll_interval)
 
        logger.warning("Motion wait timed out after %.1f s", timeout)
        return False
 
    # ============================================================
    # Axis Enable / Select
    # ============================================================
 
    def enable_axis(self, axis: int):
        """
        Enable a simultaneous axis (ACTI:AXISX:ENAB 1).
 
        For a switched (sequential) axis, call select_axis() first.
 
        Args:
            axis: Axis slot number (1–12).
        """
        self.write(f"ACTI:AXIS{axis}:ENAB 1")
        logger.info(f"Axis {axis} enabled")
 
    def disable_axis(self, axis: int):
        """
        Disable an axis (ACTI:AXISX:ENAB 0).
 
        Args:
            axis: Axis slot number (1–12).
        """
        self.write(f"ACTI:AXIS{axis}:ENAB 0")
        logger.info(f"Axis {axis} disabled")
 
    def select_axis(self, axis: int):
        """
        Select a switched (sequential) axis prior to enabling it
        (ACTI:AXISX:SELE).
 
        Sending SELE to a simultaneous axis is harmless, so it is safe to
        call this unconditionally before enable_axis() if the axis type is
        not known in advance.
 
        Args:
            axis: Axis slot number (1–12).
        """
        self.write(f"ACTI:AXIS{axis}:SELE")
        logger.info(f"Axis {axis} selected")
 
    # ============================================================
    # Axis Status / Position Queries
    # ============================================================
 
    def get_position(self, axis: int) -> float:
        """
        Return the current position of an axis in user units
        (ACTI:AXISX:POSI?).
 
        Args:
            axis: Axis slot number (1–12).
 
        Returns:
            Current position as a float.
        """
        return float(self.query(f"ACTI:AXIS{axis}:POSI?"))
 
    def get_velocity(self, axis: int) -> float:
        """
        Return the current velocity of an axis in user units/sec
        (ACTI:AXISX:VELO?).
 
        Args:
            axis: Axis slot number (1–12).
 
        Returns:
            Current velocity as a float.
        """
        return float(self.query(f"ACTI:AXIS{axis}:VELO?"))
 
    def get_axis_status(self, axis: int) -> int:
        """
        Return the 16-bit axis status word (ACTI:AXISX:STAT?).
 
        Use the AXIS_STAT_* class constants to decode individual bits.
 
        Args:
            axis: Axis slot number (1–12).
 
        Returns:
            16-bit status integer.
        """
        return int(self.query(f"ACTI:AXIS{axis}:STAT?"))
 
    def get_rapid_status(self, axis: int) -> Tuple[float, float, int]:
        """
        Return position, velocity, and status in a single query
        (ACTI:AXISX:RAPI?).
 
        Args:
            axis: Axis slot number (1–12).
 
        Returns:
            Tuple of (position, velocity, status_word).
        """
        response = self.query(f"ACTI:AXIS{axis}:RAPI?")
        parts = response.split(',')
        return float(parts[0]), float(parts[1]), int(parts[2])
 
    # ============================================================
    # Motion Commands
    # ============================================================
 
    def move_absolute(self, axis: int, position: float,
                      direction: str = DIR_AUTO, wait: bool = True):
        """
        Move an axis to an absolute position (TYPE 0 — position move).
 
        Sequence per manual §5.3.2.5:
          1. Set MOTI:TYPE to 0 (position)
          2. Set MOTI:POSI with target position and direction
          3. Issue MOTI:ENAB (no argument) to start the move
 
        Args:
            axis:      Axis slot number (1–12).
            position:  Target position in user units.
            direction: Travel direction — DIR_FORWARD ('P'), DIR_REVERSE
                       ('N'), or DIR_AUTO ('A', default).  For a rotary
                       axis DIR_AUTO lets the ELE-IPC choose the shortest
                       path.
            wait:      If True, block until motion completes.
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:TYPE {self.MOTI_TYPE_POSITION}")
        self.write(f"ACTI:AXIS{axis}:MOTI:POSI {position},{direction}")
        self.write(f"ACTI:AXIS{axis}:MOTI:ENAB")   # trigger only — no argument
        logger.info(f"Axis {axis} moving to position {position} (dir={direction})")
 
        if wait:
            self.wait_motion_complete()
 
    def move_relative(self, axis: int, increment: float, wait: bool = True):
        """
        Jog an axis by a relative increment from its last commanded position
        (TYPE 1 — jog move).
 
        Sequence per manual §5.3.2.5:
          1. Set MOTI:TYPE to 1 (jog)
          2. Set MOTI:JOG with signed increment
          3. Issue MOTI:ENAB (no argument) to start the move
 
        Args:
            axis:      Axis slot number (1–12).
            increment: Signed jog size in user units.  Positive = forward.
            wait:      If True, block until motion completes.
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:TYPE {self.MOTI_TYPE_JOG}")
        self.write(f"ACTI:AXIS{axis}:MOTI:JOG {increment}")
        self.write(f"ACTI:AXIS{axis}:MOTI:ENAB")   # trigger only — no argument
        logger.info(f"Axis {axis} jogging by {increment}")
 
        if wait:
            self.wait_motion_complete()
 
    def set_velocity_mode(self, axis: int, velocity: float):
        """
        Command an axis to move at a continuous velocity with no defined
        endpoint (TYPE 2 — velocity move).
 
        A negative velocity is reverse/down; positive is forward/up.
        The velocity value temporarily replaces the axis Slew Velocity.
        Call stop_axis() or abort() to end the move.
 
        Note: Not valid for virtual axes.
 
        Args:
            axis:     Axis slot number (1–12).
            velocity: Signed velocity in user units/sec.
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:TYPE {self.MOTI_TYPE_VELOCITY}")
        self.write(f"ACTI:AXIS{axis}:MOTI:VELO {velocity}")
        self.write(f"ACTI:AXIS{axis}:MOTI:ENAB")   # trigger only — no argument
        logger.info(f"Axis {axis} velocity mode at {velocity} u/s")
 
    def set_torque_mode(self, axis: int, torque_pct: float):
        """
        Command an axis to apply a continuous torque (TYPE 4 — torque move).
 
        Torque is expressed as a percentage of maximum (+/- 100 %).
        Negative is reverse/down; positive is forward/up.
        Call stop_axis() or abort() to end the move.
 
        Note: Not valid for virtual axes.
 
        Args:
            axis:       Axis slot number (1–12).
            torque_pct: Signed torque percentage (-100.0 to +100.0).
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:TYPE {self.MOTI_TYPE_TORQUE}")
        self.write(f"ACTI:AXIS{axis}:MOTI:TORQ {torque_pct}")
        self.write(f"ACTI:AXIS{axis}:MOTI:ENAB")   # trigger only — no argument
        logger.info(f"Axis {axis} torque mode at {torque_pct}%")
 
    def index_axis(self, axis: int, direction: str = DIR_AUTO,
                   velocity: float = 0.0, wait: bool = True):
        """
        Index a physical axis (find home via index pulse) (TYPE 3 — index move).
 
        Sequence per manual §5.3.2.5:
          1. Set MOTI:TYPE to 3 (index)
          2. Set MOTI:INDE with direction and velocity
          3. Issue MOTI:ENAB (no argument) to start the move
 
        Note: Only valid for encoder-based physical axes.
 
        Args:
            axis:      Axis slot number (1–12).
            direction: DIR_FORWARD ('P'), DIR_REVERSE ('N'), or DIR_AUTO
                       ('A', default).
            velocity:  Indexing speed in user units/sec (positive value).
                       Pass 0 to use the configured slew velocity.
            wait:      If True, block until indexing completes.
        """
        self.write(f"ACTI:AXIS{axis}:MOTI:TYPE {self.MOTI_TYPE_INDEX}")
        self.write(f"ACTI:AXIS{axis}:MOTI:INDE {direction},{velocity}")
        self.write(f"ACTI:AXIS{axis}:MOTI:ENAB")   # trigger only — no argument
        logger.info(f"Axis {axis} indexing (dir={direction}, vel={velocity})")
 
        if wait:
            self.wait_motion_complete()
 
    # ============================================================
    # Configuration Commands
    # ============================================================
 
    def set_slew_velocity(self, axis: int, velocity: float):
        """
        Set the slew (commanded) velocity used for position and jog moves
        (CONF:AXISX:SERVo:SLEWvelocity).
 
        The value must be positive and greater than zero, and must be less
        than or equal to the axis maximum velocity.
 
        Args:
            axis:     Axis slot number (1–12).
            velocity: Slew velocity in user units/sec (positive).
        """
        self.write(f"CONF:AXIS{axis}:SERVo:SLEWvelocity {velocity}")
        logger.info(f"Axis {axis} slew velocity set to {velocity}")
 
    def get_max_velocity(self, axis: int) -> float:
        """
        Query the maximum velocity for an axis
        (CONF:AXISX:SERVo:MAXVelocity?).
 
        Args:
            axis: Axis slot number (1–12).
 
        Returns:
            Maximum velocity as a float.
        """
        return float(self.query(f"CONF:AXIS{axis}:SERVo:MAXVelocity?"))
 
    def set_position_units(self, axis: int, units: int):
        """
        Set the position units for an axis (CONF:AXISX:POSItion:UNITs).
 
        Units codes (must match the intrinsic axis type — rotary or linear):
            0 = encoder counts
            1 = mm         (linear)
            2 = cm         (linear)
            3 = meters     (linear)
            4 = inches     (linear)
            5 = feet       (linear)
            6 = degrees    (rotary)
            7 = radians    (rotary)
            8 = milli-radians (rotary)
            9 = revolutions   (rotary)
 
        Args:
            axis:  Axis slot number (1–12).
            units: Integer unit code from the list above.
        """
        self.write(f"CONF:AXIS{axis}:POSItion:UNITs {units}")
        logger.info(f"Axis {axis} units set to code {units}")
 
    def set_position_threshold(self, axis: int, threshold: float):
        """
        Set the position completion threshold for an axis
        (CONF:AXISX:POSItion:THREsold).
 
        This is the tolerance (in user units) within which a position or jog
        move is considered complete.
 
        Args:
            axis:      Axis slot number (1–12).
            threshold: Completion threshold in user units (float).
        """
        self.write(f"CONF:AXIS{axis}:POSItion:THREsold {threshold}")
        logger.info(f"Axis {axis} position threshold set to {threshold}")
 
    def save_axis_config(self, axis: int):
        """
        Persist the current CONF parameters for an axis to disk
        (CONF:AXISX:SAVE).
 
        Args:
            axis: Axis slot number (1–12).
        """
        self.write(f"CONF:AXIS{axis}:SAVE")
        logger.info(f"Axis {axis} configuration saved")
 
    # ============================================================
    # Trigger Commands
    # ============================================================
 
    def configure_triggers(self, axis: int, start: float, stop: float,
                           increment: float, enable: bool = True):
        """
        Configure position-based trigger generation.
 
        The ELE-IPC generates triggers at evenly spaced positions between
        start and stop.  The TRIG:AXIS command must be issued before
        TRIG:STAR/STOP/INCR.
 
        Args:
            axis:      Axis number to generate triggers from (1–12).
            start:     Trigger start position (user units).
            stop:      Trigger stop position (user units).
            increment: Spacing between triggers (user units).
            enable:    If True, enable trigger output immediately.
        """
        self.write(f"TRIG:AXIS {axis}")
        self.write(f"TRIG:STAR {start}")
        self.write(f"TRIG:STOP {stop}")
        self.write(f"TRIG:INCR {increment}")
 
        if enable:
            self.write("TRIG:ENAB ON")
 
        logger.info(
            f"Triggers configured: axis={axis}, start={start}, "
            f"stop={stop}, increment={increment}, enabled={enable}"
        )
 
    def enable_triggers(self):
        """Enable position trigger generation (TRIG:ENAB ON)."""
        self.write("TRIG:ENAB ON")
 
    def disable_triggers(self):
        """Disable position trigger generation (TRIG:ENAB OFF)."""
        self.write("TRIG:ENAB OFF")
 
    # ============================================================
    # Context Manager Support
    # ============================================================
 
    def __enter__(self):
        self.connect()
        return self
 
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()