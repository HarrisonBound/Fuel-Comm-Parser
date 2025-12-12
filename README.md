# Forecourt Communication Listener

## Project Overview

This is a small individual Python project designed to read and parse DART protocol communications between Forecourt Controllers (FCCs) and Fuel Dispensers over RS485 to verify the success of the communications, specifcally for crucial information, in this case the transmision to set the price of a particular grade of fuel. Specifically made to take inputs from Regulus FCC (by Invenco).

It extracts BCD-encoded prices, deduplicates repeated frames and prints human-readable price updates (pump, hose, price) while logging activity to a timestamped log file. The program can take either a hexdump-style log file input or can read a live serial port.

## Requirements

- Python 3.8+
- Optional: `pyserial` if you want to run against a live COM port

## Repo Breakdown

- `serialListner.py`: the python script.
- `dart3.log`: real sample of communication between an FCC and Fuel Dispenser.
- `sniffer_log_03_11_2025_223726.log`: sample output file generated after running the script.

## Using

**Replaying a saved hexdump log:**
`python serialListener.py --replay dart3.log --delay 0.02 --only-changes`

**Live COM port:**
`python serialListener.py`
`# The script will then prompt for a COM port (eg. COM3)`

## Common Flags
- `--replay, -r`: used to denote that you are reading from a log file
- `--delay, -d`: delay between feeding lines when replaying (seconds)
- `--only-changes`: print only when a price changes (suppress duplicates)

A full list can be found in the python file or by using `--help`.

## How it works

- **Hex extraction:** the script scans each input line for sequences of hex byte pairs and converts them to raw bytes.
- **Frame detection:** frames are identified by a leading `0x50` byte and a small header pattern; frames shorter than a threshold are ignored.
- **Price decoding:** prices are encoded as 2-byte BCD values (e.g., `0x38 0x25` → `3.825`). The script validates BCD nibbles before decoding.
- **Deduplication:** a short time-window dedupe prevents printing identical frames repeatedly; an option allows printing only changes.
- **Pump mapping:** the script maps observed address bytes to logical pump numbers via `PUMP_ADDR_MAP`. Unknown addresses are skipped unless `--debug-pumpmap` is used.