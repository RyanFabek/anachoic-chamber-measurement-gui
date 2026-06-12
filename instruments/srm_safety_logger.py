"""
SRM-3006 Safety Evaluation Mode - Frequency Table Measurement
This script creates a custom frequency table, measures power on each channel,
and logs results to CSV with timestamps.
 
Installation:
    pip install pyserial
 
Usage:
    python srm_safety_logger.py
"""
 
import serial
import serial.tools.list_ports
import time
import csv
from datetime import datetime
import os
import csv
import logging
 
log = logging.getLogger(__name__)
 
 
def load_frequencies_from_csv(csv_file):
    """
    Load frequency channels from CSV file
    
    CSV Format expected:
    Channel Number, Channel Name, Start Frequency (MHz), Stop Frequency (MHz), Resolution BW (kHz), ...
    
    Returns:
        List of (name, freq_low_Hz, freq_high_Hz, rbw_Hz) tuples
    """
    channels = []
    
    try:
        with open(csv_file, 'r') as f:
            reader = csv.reader(f)
            
            # Skip header lines until we find the column headers
            for row in reader:
                if row and 'Channel Number' in row[0]:
                    break
            
            # Read channel data
            for row in reader:
                if len(row) >= 5 and row[0].strip():  # Valid data row
                    try:
                        channel_name = row[1].strip()
                        freq_start_mhz = float(row[2])
                        freq_stop_mhz = float(row[3])
                        rbw_khz = float(row[4])
                        
                        # Convert to Hz
                        freq_low_hz = freq_start_mhz * 1e6
                        freq_high_hz = freq_stop_mhz * 1e6
                        rbw_hz = rbw_khz * 1e3
                        
                        channels.append((channel_name, freq_low_hz, freq_high_hz, rbw_hz))
                    except (ValueError, IndexError):
                        continue  # Skip invalid rows
        
        print(f"Loaded {len(channels)} channels from {csv_file}")
        return channels
        
    except FileNotFoundError:
        print(f"CSV file not found: {csv_file}")
        return None
    except Exception as e:
        print(f"Error reading CSV: {e}")
        return None
 
 
 
 
# ============================================================================
# CONFIGURATION - EDIT YOUR SETTINGS HERE
# ============================================================================
 
# CSV file containing frequency channels
FREQUENCY_CSV_FILE = "ARIA_SC6_Freq_list_80_MHz_to_1000_MHz_FM_Band.csv"
 
# Measurement settings
# COM_PORT = "COM20"  # Change to your COM port
COM_PORT = "COM15"  # Change to your COM port
SERVICE_TABLE_NAME = "CustomFreqTable"
MEASUREMENT_INTERVAL = 1  # Seconds between measurements
NUM_MEASUREMENTS = 1000  # How many times to measure (set to 0 for continuous)
#CSV_FILENAME = "srm_measurements.csv"
#time = str(datetime.now().time()).replace(':','.')
CSV_FILENAME =  f"{str(datetime.now()).replace(':','.')}-srm_measurements.csv"
 
 
 
# ============================================================================
 
 
class SRM3006SafetyLogger:
    """SRM-3006 Safety mode logger"""
    
    def __init__(self, port, baudrate=115200):
        self.port = port
        self.baudrate = baudrate
        self.ser = None
        
    def connect(self):
        """Connect to device"""
        try:
            self.ser = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=3.0
            )
            time.sleep(0.5)
            print(f"Connected to {self.port}")
            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            return False
    
    def disconnect(self):
        """Disconnect from device"""
        if self.ser and self.ser.is_open:
            try:
                self.send_command("REMOTE OFF")
            except:
                pass
            self.ser.close()
            print("Disconnected")
    
    def send_command(self, command):
        """Send command and get response"""
        if not command.endswith(';'):
            command += ';'
        
        self.ser.reset_input_buffer()
        self.ser.write(command.encode('ascii'))
        self.ser.flush()
        
        response = ""
        start_time = time.time()
        while time.time() - start_time < 3.0:
            if self.ser.in_waiting > 0:
                char = self.ser.read(1).decode('ascii', errors='ignore')
                response += char
                if char == ';':
                    break
        
        return response.strip()
    
    def parse_response(self, response):
        """Parse response into data and error code"""
        response = response.rstrip(';')
        parts = response.split(',')
        
        if not parts:
            return [], 999
        
        try:
            error_code = int(parts[-1])
            data = parts[:-1] if len(parts) > 1 else []
            return data, error_code
        except ValueError:
            return parts, 999
    
    def create_service_table(self, channels, table_name):
        """
        Create a service table from frequency list
        
        Args:
            channels: List of (name, f_low, f_high, rbw) tuples
            table_name: Name for the service table
        """
        print(f"\nCreating service table: {table_name}")
        print(f"  Channels: {len(channels)}")
        
        # Build the SRV_DS command
        short_name = table_name[:15]  # Max 15 chars
        long_name = table_name[:35]   # Max 35 chars
        num_services = len(channels)
        
        # Start building command
        cmd_parts = [f'SRV_DS "{short_name}","{long_name}",{num_services}']
        
        # Add each channel
        for name, f_low, f_high, rbw in channels:
            channel_name = name[:15]  # Max 15 chars
            cmd_parts.append(f'{f_low},{f_high},{rbw},"{channel_name}"')
        
        command = ','.join(cmd_parts)
        
        print(f"  Sending command...")
        response = self.send_command(command)
        data, error = self.parse_response(response)
        
        if error == 0:
            print(f"  Service table created successfully")
            return True
        else:
            print(f"  Failed to create service table (error {error})")
            return False
    
    def select_service_table(self, table_name):
        """Activate the service table"""
        print(f"\nSelecting service table: {table_name}")
        response = self.send_command(f'SRV_SEL "{table_name}"')
        data, error = self.parse_response(response)
        
        if error == 0:
            print(f"  Service table selected")
            return True
        else:
            print(f"  Failed to select service table (error {error})")
            return False
    
    def set_safety_mode(self):
        """Switch to SAFETY mode"""
        print("\nSetting SAFETY mode...")
        response = self.send_command("MODE SAFETY")
        data, error = self.parse_response(response)
        
        if error == 0:
            print("  SAFETY mode activated")
            return True
        else:
            print(f"  Failed to set SAFETY mode (error {error})")
            return False
    
    def set_unit_vm(self):
        """Set unit to dBm"""
        print("\nSetting unit to V/m...")
        response = self.send_command("UNIT V/m")
        data, error = self.parse_response(response)
        
        if error == 0:
            print("  Unit set to V/m")
            return True
        else:
            print(f"  Failed to set unit (error {error})")
            return False
    
    def start_measurement(self):
        """Start measurement"""
        response = self.send_command("MEAS_START")
        data, error = self.parse_response(response)
        return error == 0
    
    def stop_measurement(self):
        """Stop measurement"""
        response = self.send_command("MEAS_STOP")
        data, error = self.parse_response(response)
        return error == 0
    
    def get_safety_measurements(self, smu_ch_num=1):
        """
        Get SAFETY mode measurements.
 
        Parameters
        ----------
        smu_ch_num : int
            1-based index of the channel to log at INFO level (used for
            quick console feedback). All channels are still returned.
            Default is 1 (first channel in the service table).
 
        Returns:
            List of dicts with channel measurements, or None on error.
        """
        # Query SAFETY measurement with ACT trace
        response = self.send_command("SAFETY? ACT")
        data, error = self.parse_response(response)
        
        if error != 0:
            print(f"  Error reading measurements (error {error})")
            return None
        
        # Parse SAFETY response
        # Format: <SweepCounter>,<SweepTime>,<AVGProgress>,<NoOfSpatialAVG>,
        #         <Others>,<RBWMode>,<NoOfTraces>,
        #         <ActTrace>,<Overdriven>,<TotalValue>,<TotalNoiseFlag>,<OthersValue>,<OthersNoiseFlag>,
        #         <NoOfValues>,{<Value>,<NoiseFlag>,<ServName>,<RBW>,<Fmin>,<Fmax>}<e>
        
        try:
            idx = 0
            sweep_counter = data[idx]; idx += 1
            sweep_time = data[idx]; idx += 1
            avg_progress = data[idx]; idx += 1
            spatial_avg = data[idx]; idx += 1
            others = data[idx]; idx += 1
            rbw_mode = data[idx]; idx += 1
            num_traces = data[idx]; idx += 1
            
            # Skip to trace data
            act_trace = data[idx]; idx += 1
            overdriven = data[idx].strip(); idx += 1
            total_value = data[idx]; idx += 1
            total_noise = data[idx]; idx += 1
            others_value = data[idx]; idx += 1
            others_noise = data[idx]; idx += 1
            num_values = int(data[idx]); idx += 1
 
            if overdriven not in ("0", ""):
                log.warning(
                    "[SRM] Overdriven flag set — signal exceeds Measurement Range. "
                    "Values are unreliable. Increase distance or adjust MR."
                )
 
            # Extract channel measurements
            measurements = []
            for i in range(num_values):
                if idx + 5 < len(data):
                    value = float(data[idx])
                    noise_flag = data[idx + 1]
                    serv_name = data[idx + 2].strip('"')
                    rbw = float(data[idx + 3])
                    fmin = float(data[idx + 4])
                    fmax = float(data[idx + 5])
 
                    measurements.append({
                        'channel': serv_name,
                        'power_vm': value,
                        'noise_flag': noise_flag,
                        'overdriven': overdriven not in ("0", ""),
                        'rbw_hz': rbw,
                        'freq_min_hz': fmin,
                        'freq_max_hz': fmax
                    })
 
                    idx += 6
            log.info(str(measurements[int(smu_ch_num)-1]['power_vm']) + " V/m")
            return measurements
            
        except Exception as e:
            print(f"  Error parsing measurements: {e}")
            return None
 
 
def write_csv_header(filename):
    """Write CSV header"""
    with open(filename, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            'Timestamp',
            'Channel Name',
            'Power (V/m)',
            'Noise Flag',
            'Freq Min (Hz)',
            'Freq Max (Hz)',
            'RBW (Hz)'
        ])
 
 
def append_measurement_to_csv(filename, timestamp, measurement):
    """Append measurement to CSV"""
    with open(filename, 'a', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            timestamp,
            measurement['channel'],
            measurement['power_vm'],
            measurement['noise_flag'],
            measurement['freq_min_hz'],
            measurement['freq_max_hz'],
            measurement['rbw_hz']
        ])
 
 
def find_com_port():
    """Helper to find COM port"""
    ports = serial.tools.list_ports.comports()
    if not ports:
        print("No COM ports found!")
        return None
    
    print("\nAvailable COM ports:")
    for i, port in enumerate(ports):
        print(f"  {i}: {port.device} - {port.description}")
    
    choice = input("\nEnter port number or name (e.g., COM3): ").strip()
    
    try:
        idx = int(choice)
        return ports[idx].device
    except ValueError:
        return choice.upper()
 
 
def main():
    """Main program"""
    print("="*70)
    print(" SRM-3006 SAFETY Mode Frequency Logger")
    print("="*70)
    
    
    # Load Frequencies from CSV
    FREQUENCY_CHANNELS = load_frequencies_from_csv(FREQUENCY_CSV_FILE)
    
    if not FREQUENCY_CHANNELS:
        print("Failed to load frequency channels from CSV")
        return
    
    # Get COM port
    if COM_PORT == "AUTO":
        port = find_com_port()
        if not port:
            return
    else:
        port = COM_PORT
    
    print(f"\nConfiguration:")
    print(f"  COM Port: {port}")
    print(f"  Service Table: {SERVICE_TABLE_NAME}")
    print(f"  Channels: {len(FREQUENCY_CHANNELS)}")
    print(f"  Measurement Interval: {MEASUREMENT_INTERVAL} seconds")
    print(f"  CSV Output: {CSV_FILENAME}")
    
    # Display frequency table
    print(f"\nFrequency Channels:")
    for i, (name, f_low, f_high, rbw) in enumerate(FREQUENCY_CHANNELS, 1):
        print(f"  {i}. {name}: {f_low/1e6:.1f} - {f_high/1e6:.1f} MHz (RBW: {rbw/1e3:.0f} kHz)")
    
    input("\nPress Enter to start...")
    
    # Create logger instance
    logger = SRM3006SafetyLogger(port=port)
    
    try:
        # Connect
        if not logger.connect():
            return
        
        # Activate remote mode
        print("\nActivating remote mode...")
        response = logger.send_command("REMOTE ON")
        data, error = logger.parse_response(response)
        if error != 0:
            print("  Failed to activate remote mode")
            return
        print("  Remote mode activated")
        
        # Create service table
        if not logger.create_service_table(FREQUENCY_CHANNELS, SERVICE_TABLE_NAME):
            return
        
        # Select service table
        if not logger.select_service_table(SERVICE_TABLE_NAME):
            return
        
        # Set SAFETY mode
        if not logger.set_safety_mode():
            return
        
        # Set unit to dBm
        if not logger.set_unit_vm():
            return
        
        # Start measurement
        print("\nStarting measurements...")
        if not logger.start_measurement():
            print("  Failed to start measurement")
            return
        print("  Measurement started")
        
        # Wait for first measurement to stabilize
        print("\nWaiting for measurement to stabilize...")
        time.sleep(3)
        
        # Initialize CSV file
        write_csv_header(CSV_FILENAME)
        print(f"\nCreated CSV file: {CSV_FILENAME}")
        
        # Measurement loop
        print("\n" + "="*70)
        print(" Starting measurement loop")
        print("="*70)
        print("Press Ctrl+C to stop\n")
        
        measurement_count = 0
        
        while True:
            # Get current timestamp
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            # Get measurements
            measurements = logger.get_safety_measurements()
            
            if measurements:
                print(f"\n[{timestamp}] Measurement #{measurement_count + 1}")
                print("-" * 70)
                
                for meas in measurements:
                    power = meas['power_vm']
                    channel = meas['channel']
                    noise = meas['noise_flag']
                    
                    # Format output
                    print(f"  {channel:20s}  {power:>10.3f} V/m  [{noise}]")
                    
                    # Write to CSV
                    append_measurement_to_csv(CSV_FILENAME, timestamp, meas)
                
                print("-" * 70)
                print(f"Data logged to {CSV_FILENAME}")
                
                measurement_count += 1
                
                # Check if we should stop
                if NUM_MEASUREMENTS > 0 and measurement_count >= NUM_MEASUREMENTS:
                    print(f"\nCompleted {NUM_MEASUREMENTS} measurements")
                    break
            else:
                print(f"[{timestamp}] Failed to get measurements")
            
            # Wait for next measurement
            if NUM_MEASUREMENTS == 0 or measurement_count < NUM_MEASUREMENTS:
                print(f"\nWaiting {MEASUREMENT_INTERVAL} seconds...")
                time.sleep(MEASUREMENT_INTERVAL)
        
        # Stop measurement
        print("\nStopping measurement...")
        logger.stop_measurement()
        
        print("\n" + "="*70)
        print(f" COMPLETE - {measurement_count} measurements logged")
        print(f" Data saved to: {CSV_FILENAME}")
        print("="*70)
        
    except KeyboardInterrupt:
        print("\n\nStopped by user")
        logger.stop_measurement()
        print(f"\nData saved to: {CSV_FILENAME}")
    
    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()
    
    finally:
        logger.disconnect()
 
 
if __name__ == "__main__":
    main()