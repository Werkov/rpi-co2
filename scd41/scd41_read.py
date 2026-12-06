#!/usr/bin/env python3
"""
Zero-dependency Sensirion SCD41 I2C driver and CLI for Home Assistant.
Aligned with Sensirion SCD4x Datasheet (D1).
"""

import argparse
import fcntl
import json
import os
import sys
import time

I2C_SLAVE = 0x0703

# Sensirion SCD4x Command Opcodes (Datasheet Section 3)
CMD_START_PERIODIC = b"\x21\xb1"
CMD_START_LOW_POWER_PERIODIC = b"\x21\xac"
CMD_READ_MEASUREMENT = b"\xec\x05"
CMD_STOP_PERIODIC = b"\x3f\x86"

CMD_SET_TEMP_OFFSET = b"\x24\x1d"
CMD_GET_TEMP_OFFSET = b"\x23\x18"
CMD_SET_ALTITUDE = b"\x24\x27"
CMD_GET_ALTITUDE = b"\x23\x22"
CMD_SET_AMBIENT_PRESSURE = b"\xe0\x00"

CMD_PERFORM_FRC = b"\x36\x2f"
CMD_SET_ASC = b"\x24\x16"
CMD_GET_ASC = b"\x23\x13"
# XXX implement CMD_SET_ASC_TARGET b"\x24\x3a"
# XXX implement CMD_GET_ASC_TARGET b"\x23\x3f"

CMD_GET_DATA_READY = b"\xe4\xb8"
CMD_PERSIST_SETTINGS = b"\x36\x15"


class SCD41Error(Exception):
    """Raised on I2C communication, CRC mismatch, or sensor state error."""


class SCD41Sensor:
    """Sensirion SCD41 I2C driver backed by a plain config dictionary."""

    def __init__(self, config: dict) -> None:
        self.config = config
        self.device = str(config.get("device", "/dev/i2c-1"))
        raw_addr = config.get("address", 0x62)
        self.address = int(raw_addr, 0) if isinstance(raw_addr, str) else int(raw_addr)
        self._fd: int | None = None

    def __enter__(self) -> "SCD41Sensor":
        self._fd = os.open(self.device, os.O_RDWR)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX)
            fcntl.ioctl(self._fd, I2C_SLAVE, self.address)
        except Exception:
            os.close(self._fd)
            self._fd = None
            raise
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    @staticmethod
    def _crc8(data: bytes) -> int:
        crc = 0xFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                crc = ((crc << 1) ^ 0x31) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
        return crc

    def _encode_word(self, value: int) -> bytes:
        word = (value & 0xFFFF).to_bytes(2, "big")
        return word + bytes([self._crc8(word)])

    def _write_cmd(self, cmd: bytes, arg: int | None = None, wait_s: float = 0.001) -> None:
        assert self._fd is not None
        payload = cmd if arg is None else cmd + self._encode_word(arg)
        try:
            os.write(self._fd, payload)
        except OSError as err:
            raise SCD41Error(f"I2C write failed for 0x{cmd.hex()}: {err}") from err
        if wait_s > 0:
            time.sleep(wait_s)

    def _read_words(self, count: int) -> list[int]:
        assert self._fd is not None
        try:
            raw = os.read(self._fd, count * 3)
        except OSError as err:
            raise SCD41Error(f"I2C read failed: {err}") from err

        if len(raw) != count * 3:
            raise SCD41Error(f"Expected {count * 3} bytes, got {len(raw)}")

        words: list[int] = []
        for i in range(0, len(raw), 3):
            word = raw[i : i + 2]
            if self._crc8(word) != raw[i + 2]:
                raise SCD41Error(f"CRC-8 mismatch at word {i // 3}")
            words.append(int.from_bytes(word, "big"))
        return words

    def _read_reg(self, cmd: bytes, count: int = 1, wait_s: float = 0.001) -> list[int]:
        self._write_cmd(cmd, wait_s=wait_s)
        return self._read_words(count)

    # --- Measurement Control ---

    def start_measurement(self) -> None:
        mode = self.config.get("measurement_mode", "periodic")
        cmd = CMD_START_LOW_POWER_PERIODIC if mode == "low_power" else CMD_START_PERIODIC
        self._write_cmd(cmd, wait_s=0.001)

    def stop_measurement(self) -> None:
        # Datasheet Section 3.5.3: 500 ms command execution time
        self._write_cmd(CMD_STOP_PERIODIC, wait_s=0.500)

    def is_data_ready(self) -> bool:
        status = self._read_reg(CMD_GET_DATA_READY, 1, wait_s=0.001)[0]
        return (status & 0x07FF) != 0

    def read_measurement(self) -> dict:
        """Read CO2, temperature, and humidity using the sensor's active configuration."""
        if not self.is_data_ready():
            try:
                self.start_measurement()
            except SCD41Error:
                # Expected NACK if periodic measurement is already running
                pass

            mode = self.config.get("measurement_mode", "periodic")
            wait_s = 30.5 if mode == "low_power" else 5.2
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                if self.is_data_ready():
                    break
                time.sleep(wait_s / 5)

        if not self.is_data_ready():
            raise SCD41Error("Timed out waiting for SCD41 data_ready flag")

        co2_raw, temp_raw, hum_raw = self._read_reg(CMD_READ_MEASUREMENT, 3, wait_s=0.001)
        temperature = -45.0 + 175.0 * (temp_raw / 65535.0)
        humidity = 100.0 * (hum_raw / 65535.0)

        return {
            "co2": co2_raw,
            "temperature": round(temperature, 2),
            "humidity": round(humidity, 2),
        }

    # --- Explicit Administrative Configuration & Calibration ---

    def apply_settings(self, persist: bool = False) -> dict:
        """Apply compensation and ASC parameters from config; optionally persist to EEPROM."""
        applied: dict = {}

        ambient_pressure = self.config.get("ambient_pressure")
        if ambient_pressure is not None:
            pressure_hpa = int(ambient_pressure)
            self._write_cmd(CMD_SET_AMBIENT_PRESSURE, pressure_hpa, wait_s=0.001)
            applied["ambient_pressure"] = pressure_hpa

        # Idle-only registers: stop periodic measurement first (ignore NACK if already idle)
        try:
            self.stop_measurement()
        except SCD41Error:
            pass

        try:
            if "temperature_offset" in self.config:
                offset_c = float(self.config["temperature_offset"])
                offset_raw = round(offset_c * 65536.0 / 175.0)
                self._write_cmd(CMD_SET_TEMP_OFFSET, offset_raw, wait_s=0.001)
                applied["temperature_offset"] = offset_c

            if ambient_pressure is None and "altitude" in self.config:
                altitude_m = int(self.config["altitude"])
                self._write_cmd(CMD_SET_ALTITUDE, altitude_m, wait_s=0.001)
                applied["altitude"] = altitude_m

            if "automatic_self_calibration" in self.config:
                asc_enabled = bool(self.config["automatic_self_calibration"])
                self._write_cmd(CMD_SET_ASC, 1 if asc_enabled else 0, wait_s=0.001)
                applied["automatic_self_calibration"] = asc_enabled

            if persist:
                # Datasheet Section 3.9.1: 800 ms execution time, max 2000 write cycles
                self._write_cmd(CMD_PERSIST_SETTINGS, wait_s=0.800)
                applied["persisted"] = True
        finally:
            self.start_measurement()

        return applied

    def force_recalibration(self, target_co2_ppm: int, persist: bool = False) -> dict:
        """
        Perform Forced Recalibration (Datasheet Section 3.7.1).
        Sensor should first operate >= 3 minutes in a known CO2 concentration.
        """
        try:
            self.stop_measurement()
        except SCD41Error:
            pass

        try:
            self._write_cmd(CMD_PERFORM_FRC, int(target_co2_ppm), wait_s=0.400)
            result = self._read_words(1)[0]
            if result == 0xFFFF:
                raise SCD41Error("Forced recalibration failed (sensor returned 0xFFFF)")

            out: dict = {
                "frc_target_ppm": int(target_co2_ppm),
                "frc_correction_ppm": result - 0x8000,
            }
            if persist:
                self._write_cmd(CMD_PERSIST_SETTINGS, wait_s=0.800)
                out["persisted"] = True
            return out
        finally:
            self.start_measurement()


def main() -> int:
    default_cfg = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "scd41_config.json"
    )
    parser = argparse.ArgumentParser(description="Sensirion SCD41 I2C reader & admin tool.")
    parser.add_argument(
        "-c",
        "--config",
        default=default_cfg,
        help=f"Path to JSON config file (default: {default_cfg})",
    )
    action_group = parser.add_mutually_exclusive_group()
    action_group.add_argument(
        "--apply-config",
        action="store_true",
        help="Write compensation and ASC settings from config file to the sensor.",
    )
    action_group.add_argument(
        "--frc",
        type=int,
        metavar="PPM",
        help="Run Forced Recalibration against reference CO2 concentration (e.g. 420).",
    )
    parser.add_argument(
        "--persist",
        action="store_true",
        help="Commit changes to non-volatile EEPROM (use with --apply-config or --frc).",
    )
    args = parser.parse_args()

    try:
        with open(args.config, "r", encoding="utf-8") as fh:
            config = json.load(fh)

        with SCD41Sensor(config) as sensor:
            if args.apply_config:
                result = sensor.apply_settings(persist=args.persist)
            elif args.frc is not None:
                result = sensor.force_recalibration(args.frc, persist=args.persist)
            else:
                result = sensor.read_measurement()

        print(json.dumps(result))
        return 0
    except (OSError, ValueError, SCD41Error) as err:
        print(json.dumps({"error": str(err)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
