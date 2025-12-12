#!/usr/bin/env python3
"""
Usage examples:
  python serialListener.py --replay dart3.log --delay 0.02 --only-changes
  python serialListener.py --replay dart8.log --delay 0.02 --only-changes
"""

import re, time, argparse
from datetime import datetime
from collections import deque

try:
    import serial
    SERIAL_AVAILABLE = True
except Exception:
    SERIAL_AVAILABLE = False

# ---------- Utilities ----------
def now_ts():
    return datetime.now().strftime("%H:%M:%S")

def log_message(log_file, message):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_file.write(f"[{ts}] {message}\n")
    log_file.flush()

def format_hex_spaced(byte_data):
    return ' '.join(f"{b:02X}" for b in byte_data)

def bcd_to_int_2bytes(bcd_bytes):
    if len(bcd_bytes) != 2:
        raise ValueError("expected 2 bytes")
    b0, b1 = bcd_bytes
    hi1, lo1 = (b0 >> 4) & 0xF, b0 & 0xF
    hi2, lo2 = (b1 >> 4) & 0xF, b1 & 0xF
    return hi1*1000 + lo1*100 + hi2*10 + lo2

def is_bcd_valid(bcd_bytes):
    if len(bcd_bytes) != 2: return False
    for b in bcd_bytes:
        if ((b >> 4) & 0xF) > 9 or (b & 0xF) > 9:
            return False
    return True

# ---------- Hex extraction ----------
HEX_SEQ_RE = re.compile(r'((?:\b[0-9A-Fa-f]{2}\b(?:\s+|$)){4,})')
PAIR_RE = re.compile(r'\b([0-9A-Fa-f]{2})\b')

def extract_bytes_from_hexdump_line(line, min_pairs=4):
    m = HEX_SEQ_RE.search(line)
    if not m: return b''
    pairs = PAIR_RE.findall(m.group(1))
    if len(pairs) < min_pairs: return b''
    return bytes(int(p,16) for p in pairs)

# ---------- Dedup ----------
class RecentFrames:
    def __init__(self, window_ms=500, ignore_seq_byte=True):
        self.window = window_ms / 1000.0
        self.buf = deque()
        self.ignore_seq = ignore_seq_byte

    def _norm_key(self, raw: bytes) -> bytes:
        if self.ignore_seq and len(raw) > 1:
            return raw[:1] + raw[2:]
        return raw

    def is_duplicate(self, raw):
        now = time.time()
        while self.buf and (now - self.buf[0][1]) > self.window:
            self.buf.popleft()
        key = self._norm_key(raw)
        for r,t in self.buf:
            if self._norm_key(r) == key:
                return True
        self.buf.append((raw, now))
        return False

# ---------- Heuristics ----------
EXPECTED_HEADER = [0x01,0x01,0x03,0x05,0x03]

def header_match_count(msg):
    return sum(1 for i,exp in enumerate(EXPECTED_HEADER)
               if 2+i < len(msg) and msg[2+i]==exp)

def is_likely_price_frame(msg, max_pump=7, min_header_matches=3):
    if not msg or msg[0] != 0x50: return False
    if len(msg) < 12: return False
    if header_match_count(msg) < min_header_matches: return False
    if len(msg) >= 10 and is_bcd_valid(msg[8:10]): return True
    return False

# ---------- Price state ----------
class PriceState:
    def __init__(self): self.last = {}
    def get(self, pump, hose): return self.last.get((pump,hose))
    def update(self, pump, hose, mils): self.last[(pump,hose)] = mils

# ---------- Pump address mapping ----------
PUMP_ADDR_MAP = {
    0x30: 1,  # "P0" = Pump 1
    0x31: 1,
    0x32: 1,
    0x33: 1,
    0x34: 1,  # "P4" = Pump 1 (alternate address for same pump)
    0x35: 1,
    0x36: 1,
    # Extend this dictionary as more addresses are observed in logs.
}

# ---------- Price extraction ----------
def extract_hose_prices(msg, treat_0933_terminator=True):
    prices = []
    if len(msg) >= 10 and is_bcd_valid(msg[8:10]):
        prices.append((0, msg[8:10]))
    if len(msg) >= 12:
        nxt2 = msg[10:12]
        if treat_0933_terminator and nxt2 == b'\x09\x33':
            return prices
        if msg[10] == 0x00 and len(msg) >= 13:
            hb = msg[11:13]
            if is_bcd_valid(hb):
                prices.append((1, hb))
    return prices

# ---------- Message processing ----------
def process_message_chunk(message, log_file, cfg, state):
    start_idx = message.find(b'\x50')
    if start_idx == -1: return False
    msg = message[start_idx:]
    if not is_likely_price_frame(msg, cfg['max_pump'], cfg['min_header_matches']):
        return False
    if cfg['dedup'] and cfg['recent'] and cfg['recent'].is_duplicate(msg):
        return False

    addr = msg[1]
    pump_int = PUMP_ADDR_MAP.get(addr, None)

    if pump_int is None:
        if cfg.get('debug_pumpmap'):
            print(f"[{now_ts()}] Unknown pump address byte 0x{addr:02X}, skipping frame")
        return False  # skip unmapped pumps

    ts = now_ts()
    printed = False

    for hose, pb in extract_hose_prices(msg, treat_0933_terminator=cfg['terminator_0933']):
        if pb in (b'\x00\x00', b'\x99\x99'): continue
        if not is_bcd_valid(pb): continue
        mils = bcd_to_int_2bytes(pb)
        if cfg['min_price_mils'] and mils < cfg['min_price_mils']:
            continue
        if cfg['pump_filter'] is not None and pump_int != cfg['pump_filter']:
            continue
        if cfg['hose_filter'] is not None and hose != cfg['hose_filter']:
            continue

        prev = state.get(pump_int,hose)
        if cfg['only_changes']:
            if prev is None:
                if cfg['print_initial']:
                    out=f"[{ts}] Pump {pump_int} Hose {hose} : ${mils/1000:.3f} (raw {format_hex_spaced(pb)})"
                    print(out); log_message(log_file,out); printed=True
            elif mils!=prev:
                out=f"[{ts}] Pump {pump_int} Hose {hose} : ${mils/1000:.3f} (raw {format_hex_spaced(pb)})"
                print(out); log_message(log_file,out); printed=True
        else:
            out=f"[{ts}] Pump {pump_int} Hose {hose} : ${mils/1000:.3f} (raw {format_hex_spaced(pb)})"
            print(out); log_message(log_file,out); printed=True
        state.update(pump_int,hose,mils)

    return printed

# ---------- Loop ----------
def run_sniffer_loop(byte_source_fn, log_filename, cfg, state, live_mode=False):
    buffer = bytearray()
    with open(log_filename,'a') as log_file:
        print(f"Logging to {log_filename} (live={live_mode})")
        eof=False
        while True:
            chunk = byte_source_fn()
            if chunk is None: eof=True
            elif chunk: buffer.extend(chunk)
            while True:
                try: fa=buffer.index(0xFA)
                except ValueError: break
                part=bytes(buffer[:fa+1]); del buffer[:fa+1]
                process_message_chunk(part,log_file,cfg,state)
            if eof and not buffer: break
            if eof and b'\xFA' not in buffer: break
            if not chunk: time.sleep(0.01)
    print("Replay finished and buffer empty - exiting.")

# ---------- Replay source ----------
def make_serial_source(ser):
    def _src():
        try:
            n=getattr(ser,'in_waiting',None)
            if n is None: return ser.read(128)
            return ser.read(n) if n else b''
        except Exception: return b''
    return _src

class ReplayCollector:
    def __init__(self): self.queue=[]
    def feed(self,data): self.queue.append(data)
    def source(self):
        if self.queue: return self.queue.pop(0)
        return None

# ---------- CLI ----------
def normalize_port_input(raw):
    if raw.upper().startswith('COM'): return raw.upper()
    if raw.isdigit(): return f"COM{raw}"
    return raw

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--replay','-r')
    p.add_argument('--delay','-d',type=float,default=0.001)
    p.add_argument('--min-header-matches',type=int,default=3)
    p.add_argument('--max-pump',type=int,default=15)
    p.add_argument('--dedup-ms',type=int,default=10)
    p.add_argument('--only-changes',action='store_true')
    p.add_argument('--print-initial',action='store_true')
    p.add_argument('--pump-filter',type=int,default=None)
    p.add_argument('--hose-filter',type=int,default=None)
    p.add_argument('--onebased-pump',action='store_true')
    p.add_argument('--min-price-mils',type=int,default=0)
    p.add_argument('--terminator-0933',action='store_true', default=True,
                   help="treat 0x09 0x33 after hose0 as end-of-prices marker (default on)")
    p.add_argument('--debug-pumpmap',action='store_true',
                   help="print unknown pump address bytes for mapping")
    args=p.parse_args()

    cfg={
      'min_header_matches':args.min_header_matches,
      'max_pump':args.max_pump,
      'dedup':args.dedup_ms>0,
      'recent':RecentFrames(window_ms=args.dedup_ms) if args.dedup_ms>0 else None,
      'only_changes':args.only_changes,
      'print_initial':args.print_initial,
      'pump_filter':args.pump_filter,
      'hose_filter':args.hose_filter,
      'onebased_pump':args.onebased_pump,
      'min_price_mils':args.min_price_mils if args.min_price_mils>0 else None,
      'terminator_0933': args.terminator_0933,
      'debug_pumpmap': args.debug_pumpmap,
    }

    state=PriceState()
    logfn=f"sniffer_log_{datetime.now().strftime('%d_%m_%Y_%H%M%S')}.log"

    if args.replay:
        coll=ReplayCollector()
        with open(args.replay,'rb') as f:
            for raw in f:
                line=raw.decode('utf-8','ignore').rstrip()
                b=extract_bytes_from_hexdump_line(line,4)
                if b: coll.feed(b)
                if args.delay: time.sleep(args.delay)
        run_sniffer_loop(coll.source,logfn,cfg,state,live_mode=False)
    else:
        if not SERIAL_AVAILABLE:
            print("pyserial not available; cannot open serial port.")
            return
        port=normalize_port_input(input("Enter COM port: ").strip())
        ser=serial.Serial(port,9600,timeout=0.5)
        run_sniffer_loop(make_serial_source(ser),logfn,cfg,state,live_mode=True)
        ser.close()

if __name__=="__main__":
    main()