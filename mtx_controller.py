"""
YAMAHA MTX 4ch Mute Controller for Raspberry Pi
TCP Remote Control via SCP (Serial Control Protocol) over port 49280

Communication start sequence follows Section 4.1 of the Yamaha SCP spec:
  1. Establish TCP session
  2. Send "devstatus runmode" at intervals >= 1 second
  3. Repeat until 'OK devstatus runmode "normal"' is received
  4. Begin control operations
"""

import RPi.GPIO as GPIO
import socket
import time
import threading

# ---------------------------------------------------------------------------
# 1. Basic Configuration
# ---------------------------------------------------------------------------
TARGET_IP   = "192.168.0.7"
TARGET_PORT = 49280

# System status LED (solid = connected, blinking = waiting/disconnected)
LED_SYSTEM = 18

# ---------------------------------------------------------------------------
# 2. Channel Configuration
#    Each channel maps a physical button (GPIO IN) and LED (GPIO OUT) to
#    the MTX parameter address that controls its mute state.
# ---------------------------------------------------------------------------
CHANNELS = [
    {
        "id": 1, "btn": 17, "led": 23,
        "on":  b"set MTX:mem_512/60001/0/0/0/0/0 0 0 1\r\n",
        "off": b"set MTX:mem_512/60001/0/0/0/0/0 0 0 0\r\n",
        "get": b"get MTX:mem_512/60001/0/0/0/0/0 0 0\r\n",
        "match_on":  "60001/0/0/0/0/0 0 0 1",
        "match_off": "60001/0/0/0/0/0 0 0 0",
        "is_muted": False,
    },
    {
        "id": 2, "btn": 27, "led": 24,
        "on":  b"set MTX:mem_512/60001/0/1/0/0/0 0 0 1\r\n",
        "off": b"set MTX:mem_512/60001/0/1/0/0/0 0 0 0\r\n",
        "get": b"get MTX:mem_512/60001/0/1/0/0/0 0 0\r\n",
        "match_on":  "60001/0/1/0/0/0 0 0 1",
        "match_off": "60001/0/1/0/0/0 0 0 0",
        "is_muted": False,
    },
    {
        "id": 3, "btn": 22, "led": 25,
        "on":  b"set MTX:mem_512/60001/0/2/0/0/0 0 0 1\r\n",
        "off": b"set MTX:mem_512/60001/0/2/0/0/0 0 0 0\r\n",
        "get": b"get MTX:mem_512/60001/0/2/0/0/0 0 0\r\n",
        "match_on":  "60001/0/2/0/0/0 0 0 1",
        "match_off": "60001/0/2/0/0/0 0 0 0",
        "is_muted": False,
    },
    {
        "id": 4, "btn": 5, "led": 8,
        "on":  b"set MTX:mem_512/60001/0/3/0/0/0 0 0 1\r\n",
        "off": b"set MTX:mem_512/60001/0/3/0/0/0 0 0 0\r\n",
        "get": b"get MTX:mem_512/60001/0/3/0/0/0 0 0\r\n",
        "match_on":  "60001/0/3/0/0/0 0 0 1",
        "match_off": "60001/0/3/0/0/0 0 0 0",
        "is_muted": False,
    },
]

CMD_DEVSTATUS = b"devstatus runmode\r\n"

# Shared state (written by main thread, read by button callback / receive thread)
is_connected = False
sock_global  = None

# ---------------------------------------------------------------------------
# 3. GPIO Initialization
# ---------------------------------------------------------------------------
GPIO.setmode(GPIO.BCM)
GPIO.setup(LED_SYSTEM, GPIO.OUT)
for ch in CHANNELS:
    GPIO.setup(ch["btn"], GPIO.IN, pull_up_down=GPIO.PUD_UP)
    GPIO.setup(ch["led"], GPIO.OUT)

# ---------------------------------------------------------------------------
# 4. Helper Functions
# ---------------------------------------------------------------------------

def ts():
    """Return current time string for log prefix."""
    return time.strftime("%H:%M:%S")


def button_callback(channel_pin):
    """GPIO interrupt handler: toggle mute on button press."""
    global is_connected, sock_global
    if not is_connected or sock_global is None:
        return
    ch = next((c for c in CHANNELS if c["btn"] == channel_pin), None)
    if ch is None:
        return
    cmd = ch["off"] if ch["is_muted"] else ch["on"]
    try:
        print(f"[{ts()}] [BUTTON CH{ch['id']}] {'UNMUTE' if ch['is_muted'] else 'MUTE'} -> {repr(cmd.decode())}")
        sock_global.sendall(cmd)
    except Exception as e:
        print(f"[{ts()}] [ERROR] Button send failed: {e}")


for ch in CHANNELS:
    GPIO.add_event_detect(ch["btn"], GPIO.FALLING,
                          callback=button_callback, bouncetime=200)


def led_system_thread():
    """
    System LED indicator:
      - Disconnected : slow blink (0.5 s on / 0.5 s off)
      - Connected    : solid ON
    """
    while True:
        if not is_connected:
            GPIO.output(LED_SYSTEM, GPIO.HIGH)
            time.sleep(0.5)
            GPIO.output(LED_SYSTEM, GPIO.LOW)
            time.sleep(0.5)
        else:
            GPIO.output(LED_SYSTEM, GPIO.HIGH)
            time.sleep(0.1)


def process_line(line):
    """
    Parse a single response / notification line and update channel state.
    Handles OK, OKm, and NOTIFY responses.
    """
    for ch in CHANNELS:
        if ch["match_on"] in line:
            print(f"[{ts()}] [STATUS] CH{ch['id']} -> MUTE ON")
            ch["is_muted"] = True
            GPIO.output(ch["led"], GPIO.HIGH)
        elif ch["match_off"] in line:
            print(f"[{ts()}] [STATUS] CH{ch['id']} -> MUTE OFF")
            ch["is_muted"] = False
            GPIO.output(ch["led"], GPIO.LOW)


def handle_receive(sock):
    """
    Receive thread: reads data from the socket, splits on CR+LF,
    and dispatches complete lines to process_line().
    """
    buf = ""
    while True:
        try:
            raw = sock.recv(1024)
            if not raw:
                print(f"[{ts()}] [RECV] Connection closed by device")
                break
            buf += raw.decode(errors="replace")
            # Extract all complete lines (CR+LF terminated per SCP spec)
            while "\r\n" in buf:
                line, buf = buf.split("\r\n", 1)
                line = line.strip()
                if line:
                    print(f"[{ts()}] [RECV] {repr(line)}")
                    process_line(line)
        except Exception as e:
            print(f"[{ts()}] [RECV ERROR] {e}")
            break


def wait_for_normal(sock):
    """
    Communication Start Sequence  (spec section 4.1)
    --------------------------------------------------
    Send 'devstatus runmode' at intervals of >= 1 second.
    Repeat until the device replies with:
        OK devstatus runmode "normal"
    Once confirmed, return True.  Return False on socket error.
    """
    print(f"[{ts()}] [INIT] Waiting for device normal mode "
          f"(sending devstatus runmode every 1 s)...")
    sock.settimeout(1.5)   # allow up to 1.5 s for each individual reply

    while True:
        try:
            print(f"[{ts()}] [SEND] devstatus runmode")
            sock.sendall(CMD_DEVSTATUS)

            try:
                resp = sock.recv(1024).decode(errors="replace")
                print(f"[{ts()}] [RECV] {repr(resp.strip())}")
                # Accept both the exact documented response and any line
                # that contains devstatus runmode + normal (device firmware
                # variations may differ slightly).
                if 'OK devstatus runmode "normal"' in resp or \
                   ("devstatus runmode" in resp and "normal" in resp.lower()):
                    print(f"[{ts()}] [INIT] Device is in normal mode. Starting control.")
                    return True
            except socket.timeout:
                # No reply yet; spec says to keep retrying
                print(f"[{ts()}] [INIT] No response, retrying in 1 s...")

        except Exception as e:
            print(f"[{ts()}] [INIT ERROR] {e}")
            return False

        time.sleep(1.0)   # >= 1 second interval required by spec


# ---------------------------------------------------------------------------
# 5. Main Routine
# ---------------------------------------------------------------------------

threading.Thread(target=led_system_thread, daemon=True).start()

print(f"=== YAMAHA MTX 4ch MUTE CONTROLLER ===")
print(f"    Target : {TARGET_IP}:{TARGET_PORT}")
print(f"=======================================")

try:
    while True:
        # Reset state on each (re)connection attempt
        is_connected = False
        sock_global  = None
        for ch in CHANNELS:
            ch["is_muted"] = False
            GPIO.output(ch["led"], GPIO.LOW)

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                sock_global = s
                s.settimeout(5.0)

                print(f"[{ts()}] [CONNECT] Connecting to {TARGET_IP}:{TARGET_PORT}...")
                s.connect((TARGET_IP, TARGET_PORT))
                print(f"[{ts()}] [CONNECT] TCP session established")

                # --- Communication Start Sequence (spec 4.1) ---
                if not wait_for_normal(s):
                    raise ConnectionError("Failed to confirm device normal mode")

                # --- Initial Setup ---
                is_connected = True
                s.settimeout(None)   # blocking mode for normal operation

                # Launch receive thread
                recv_thread = threading.Thread(
                    target=handle_receive, args=(s,), daemon=True)
                recv_thread.start()

                # Parameter sync: read current mute state for all channels
                print(f"[{ts()}] [INIT] Syncing channel states...")
                for ch in CHANNELS:
                    print(f"[{ts()}] [SEND] {repr(ch['get'].decode())}")
                    s.sendall(ch["get"])
                    time.sleep(0.1)

                # --- Normal Processing: KeepAlive loop ---
                last_keepalive = time.time()
                while recv_thread.is_alive():
                    if time.time() - last_keepalive >= 10.0:
                        print(f"[{ts()}] [KEEPALIVE] devstatus runmode")
                        s.sendall(CMD_DEVSTATUS)
                        last_keepalive = time.time()
                    time.sleep(0.1)

                raise ConnectionError("Receive thread ended (connection lost)")

        except Exception as e:
            print(f"[{ts()}] [DISCONNECTED] {e}")
            is_connected = False
            sock_global  = None
            for ch in CHANNELS:
                GPIO.output(ch["led"], GPIO.LOW)
            print(f"[{ts()}] [WAIT] Reconnecting in 3 seconds...")
            time.sleep(3.0)

except KeyboardInterrupt:
    print("\n=== Program Terminated ===")
    GPIO.cleanup()
