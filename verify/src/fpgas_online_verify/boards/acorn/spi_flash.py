#!/usr/bin/env python3
"""Identify, back up and rewrite the Acorn's configuration flash through the fpgas.online Acorn SoC.

The SoC exposes LiteX's `S7SPIFlash` (a 40-bit SPI master whose clock goes out
through STARTUPE2) and a separate `flash_cs_n` GPIO. Chip select being ours to
hold is what makes this work: any transaction is "CS low, shift as many bytes
as it takes, CS high", so every opcode the part has is available from the host
and the gateware knows nothing about flash commands.

Read-only unless asked: a `Flash` refuses every opcode that is not on the read
list until it is built with `allow_write=True`, and `write` refuses the golden
slot (0x0) without `--i-know-this-writes-golden`. An image is checked against
the slot before anything is erased: the golden slot wants the flavour that
chain-loads 0x400000, the operational slot the one with the watchdog, and both
want the IDCODE of the part that is actually there. The image must also be
whole, its packets running from the sync word to a DESYNC command
(check_image_whole), so a file cut short is refused before anything is erased.

Measured on pi-sw2-p48 (Pi 5, PCIe BAR0, 2026-09-21): 32 MiB read in 58 s.

Refuses to run over PCIe while a kernel driver (litepcie.ko) is bound to the
board: the driver owns BAR0 then, and its flash ioctl does not take our lock.
Over UART it refuses while litepcie.ko is bound to any device, for the same
SPI master's sake.

Self-contained on purpose (stdlib only): the Pi hosts boot a tmpfs root with no
LiteX. Runs over PCIe BAR0 by default, or over the UART bridge with `--uart`.

    sudo fpgas-acorn-flash id
    sudo fpgas-acorn-flash dump factory.bin
    sudo fpgas-acorn-flash verify sqrl_acorn_operational.bin 0x400000
    sudo fpgas-acorn-flash write  sqrl_acorn_operational.bin 0x400000 --idcode 0x03636093
"""

import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import mmap
import os
import pathlib
import struct
import sys
import time

CSR_BASE = 0xF0000000
SPI_CONTROL = CSR_BASE + 0x3800  # csr_map: flash = 7
SPI_STATUS = CSR_BASE + 0x3804
SPI_MOSI_HI = CSR_BASE + 0x3808  # 40-bit registers, upper word first
SPI_MOSI_LO = CSR_BASE + 0x380C
SPI_MISO_HI = CSR_BASE + 0x3810
SPI_MISO_LO = CSR_BASE + 0x3814
FLASH_CS_N = CSR_BASE + 0x4000  # csr_map: flash_cs_n = 8
SHIFT_BYTES = 5
# Shared with the Acorn check (check.py, fpgas-acorn-verify): one user of the SoC's SPI master at a time. Its CS and
# shift registers are single-user: two tools interleaving would corrupt a read, or a write.
LOCK = "/run/lock/fpgas-acorn.lock"
SYSFS_PCI = "/sys/bus/pci/devices"

GOLDEN_ADDR = 0x000000
OPERATIONAL_ADDR = 0x400000
SLOT_SIZE = 4 << 20

RDID, RDSR1, RDCR, READ4, OTPR, RSFDP = 0x9F, 0x05, 0x35, 0x13, 0x4B, 0x5A
WREN, CLSR, PP4, P4E4, SE4 = 0x06, 0x30, 0x12, 0x21, 0xDC
READ_OPCODES = {RDID, RDSR1, RDCR, READ4, OTPR, RSFDP}
WRITE_OPCODES = {WREN, CLSR, PP4, P4E4, SE4}

SR_WIP, SR_E_ERR, SR_P_ERR = 0x01, 0x20, 0x40
PAGE = 256
SECTOR = 0x10000
PARAM_SECTOR = 0x1000
READ_CHUNK = 0x10000
# Parts by RDID bytes 1-3 (manufacturer, type, capacity). The 256 Mbit S25FL-S and S25FS-S share 0x010219, so
# bytes 1-3 alone name only their family, S25Fx256S (as rpi-hwid's labels.py JEDEC_PART names it).
PARTS = {0x010219: "S25Fx256S", 0x010220: "S25FL512S", 0x012018: "S25FL128S"}
# Parts by RDID byte 6, the family ID, for the bytes 1-3 it is defined for. The S25FL128S/S25FL256S datasheet
# (Infineon 002-19099 Rev. *D) and the S25FS256S datasheet, section "Device ID and Common Flash Interface
# (ID-CFI) Address Map", table "Manufacturer and Device ID": byte 4 (the ID-CFI length) is 0x4D; byte 5 is the
# sector architecture, 0x00 uniform 256 KB sectors or 0x01 4 KB parameter sectors with 64 KB sectors, which
# names no part (both layouts are the same part); byte 6 is the family, 0x80 FL-S and 0x81 FS-S. Linux's
# drivers/mtd/spi-nor/spansion.c tells s25fl256s0/1 and s25fs256s0/1 apart the same way.
PARTS_BY_FAMILY = {0x010219: {0x80: "S25FL256S", 0x81: "S25FS256S"}}
UNIQUE_ID_BYTES = 16  # OTPR from 0: the 128-bit random number Spansion programs at the factory
# Serial Flash Discoverable Parameters, JEDEC JESD216. Read SFDP is opcode 5Ah, a 3-byte address and 8 dummy
# clocks, single-bit. The SFDP header is its first two DWORDs, from address 0: bytes 0-3 are the signature,
# "SFDP" in that byte order (the DWORD 50444653h, least significant byte first), byte 4 the minor and byte 5
# the major revision, byte 6 the number of parameter headers less one, byte 7 the access protocol.
# The S25FL128S/S25FL256S has no SFDP: its datasheet (Infineon 002-19099 Rev. *D) lists no 5Ah in its command
# summary (13.1) and never mentions SFDP; the part describes itself only in its ID-CFI space, read with RDID
# (7.3, 11.2.2, 13.2). Read SFDP is not one of its commands, so its answer has no signature: "none".
# The S25FS256S does answer it.
SFDP_SIGNATURE = b"SFDP"
SFDP_HEADER_BYTES = 8

SYNC = bytes.fromhex("aa995566")
REG_CMD, REG_IDCODE, REG_WBSTAR, REG_TIMER, REG_FDRI = 0x04, 0x0C, 0x10, 0x11, 0x02
CMD_IPROG = 0xF
# The last command of every image in the pinned release (packaging/acorn-pcie/release.toml): each of its 18 .bin
# files writes CMD 0x0D once, as its last packet, and only NOPs follow it to the file's end. The FPGA has read all of
# an image once it has read that command.
CMD_DESYNC = 0xD
NOP = 0x20000000  # a type-1 packet with no operation and no words
IDCODE_MASK = 0x0FFFFFFF  # the top nibble is the silicon revision
HEADER_WORDS = 64


class FlashError(Exception):
    pass


def part(rdid):
    """The part's name from its RDID bytes: from byte 6, the family ID, where PARTS_BY_FAMILY knows it, else
    the family's name from bytes 1-3, else "unknown"."""
    jedec = int.from_bytes(rdid[:3], "big")
    family = rdid[5] if len(rdid) >= 6 else None
    return PARTS_BY_FAMILY.get(jedec, {}).get(family) or PARTS.get(jedec, "unknown")


def sfdp_revision(header):
    """The SFDP revision a JESD216 header gives, "major.minor" (as rpi-hwid writes it, "1.6"); "none" when
    the bytes do not start with the signature: the part answered Read SFDP without one; None when there are
    fewer than SFDP_HEADER_BYTES, which is not a read. rpi-hwid's sfdp_summary() decides the same way."""
    if len(header) < SFDP_HEADER_BYTES:
        return None
    if bytes(header[:4]) != SFDP_SIGNATURE:
        return "none"
    return f"{header[5]}.{header[4]}"


def image_info(data):
    """What a 7-series .bin says about itself in the configuration writes before the first data frame."""
    start = data.find(SYNC, 0, 4096)
    if start < 0:
        raise FlashError("no bitstream sync word in the first 4 KiB: this is not a 7-series .bin")
    info = {"sync_offset": start, "wbstar": None, "iprog": False, "watchdog": False, "idcode": None}
    words = [int.from_bytes(data[i : i + 4], "big") for i in range(start + 4, start + 4 + 4 * HEADER_WORDS, 4)]
    i = 0
    while i < len(words) - 1:
        word = words[i]
        i += 1
        if word >> 29 != 1 or (word >> 27) & 3 != 2:  # not a type-1 write (NOPs land here)
            continue
        reg, count = (word >> 13) & 0x3FFF, word & 0x7FF
        if reg == REG_FDRI:
            break
        if count == 1:
            value = words[i]
            if reg == REG_WBSTAR:
                info["wbstar"] = value & 0x1FFFFFFF
            elif reg == REG_TIMER:
                info["watchdog"] = bool(value & 0x40000000)
            elif reg == REG_CMD and value == CMD_IPROG:
                info["iprog"] = True
            elif reg == REG_IDCODE:
                info["idcode"] = value
        i += count
    return info


def check_image_for_slot(addr, data, idcode, allow_golden=False):
    if addr not in (GOLDEN_ADDR, OPERATIONAL_ADDR):
        raise FlashError(f"{addr:#x} is not a slot: golden is {GOLDEN_ADDR:#x}, operational is {OPERATIONAL_ADDR:#x}")
    if len(data) > SLOT_SIZE:
        raise FlashError(f"image of {len(data)} bytes does not fit the {SLOT_SIZE}-byte slot")
    info = image_info(data)
    if info["idcode"] is None or (info["idcode"] ^ idcode) & IDCODE_MASK:
        found = "none" if info["idcode"] is None else f"{info['idcode']:#010x}"
        raise FlashError(f"image IDCODE {found} is not this part's {idcode:#010x}")
    chain_loads = info["iprog"] and info["wbstar"] == OPERATIONAL_ADDR
    if addr == OPERATIONAL_ADDR:
        if chain_loads or info["iprog"]:
            raise FlashError("this image chain-loads another one (the golden flavour): not for the operational slot")
        if not info["watchdog"]:
            raise FlashError("operational image has no watchdog (TIMER_CFG): a bad one would never fall back")
    else:
        if not chain_loads:
            raise FlashError(f"golden image does not chain-load {OPERATIONAL_ADDR:#x}: use the _fallback flavour")
        if not allow_golden:
            raise FlashError("writing the golden slot needs --i-know-this-writes-golden")
    return info


def check_image_whole(data):
    """Refuse an image that does not run whole from its sync word to its DESYNC command (issue 408).

    check_image_for_slot reads only the configuration writes before the first frame data, so an image cut short
    after them passes it, is written, reads back the same, and the FPGA cannot load it. This walks every packet
    after the sync word:

    * a type-1 packet (bits 31-29 are 001) has its register in bits 26-13 and its word count in bits 10-0, as
      image_info reads it; a type-2 packet (bits 31-29 are 010) has its word count in bits 26-0, for the register of
      the type-1 packet before it. Any other word is not a packet;
    * every packet's words must be in the file;
    * frame data must be written (FDRI) before the first CMD write of DESYNC (0x0D);
    * no packet reads a register (an image to load has none, and a read's count is not of words in the file);
    * after DESYNC, the file may hold only NOPs, then erased flash (0xFF bytes, as in a slot read back from a card
      whose flash is erased after the image).

    Not checked: the CRC values, or whether the frames are the right ones. A file with the right shape but wrong
    content still loads as it did before this check, or fails in the FPGA's own CRC check."""
    start = data.find(SYNC, 0, 4096)
    if start < 0:
        raise FlashError("no bitstream sync word in the first 4 KiB: this is not a 7-series .bin")
    pos, reg, frames = start + 4, None, False
    while True:
        if pos + 4 > len(data):
            raise FlashError(f"the image ends at {len(data):#x} before any DESYNC command: it was cut short")
        word = int.from_bytes(data[pos : pos + 4], "big")
        kind, op = word >> 29, (word >> 27) & 3
        if kind == 1:
            reg, count = (word >> 13) & 0x3FFF, word & 0x7FF
        elif kind == 2 and reg is not None:
            count = word & 0x7FFFFFF
        else:
            raise FlashError(f"word {word:#010x} at {pos:#x} is not a configuration packet: the image is damaged")
        if op == 1:  # a read's count is of words the FPGA sends back, not words here: no image to load has one
            raise FlashError(f"the packet at {pos:#x} reads a register: this is not an image to load")
        end = pos + 4 + 4 * count
        if end > len(data):
            raise FlashError(
                f"the image breaks off at {len(data):#x}: the packet at {pos:#x} needs {count} words, to {end:#x}"
            )
        if op == 2 and reg == REG_FDRI and count:
            frames = True
        desync = kind == 1 and op == 2 and reg == REG_CMD and count == 1
        if desync and int.from_bytes(data[pos + 4 : end], "big") == CMD_DESYNC:
            if not frames:
                raise FlashError(f"the image writes no frame data (FDRI) before its DESYNC command at {pos:#x}")
            pos = end
            break
        pos = end
    while pos + 4 <= len(data) and int.from_bytes(data[pos : pos + 4], "big") == NOP:
        pos += 4
    rest = data[pos:]
    bad = len(rest) - len(rest.lstrip(b"\xff"))  # the first byte that is not erased flash
    if bad < len(rest):
        at = pos + bad
        if bad == 0 and len(rest) < 4:
            raise FlashError(f"the image ends in a part word ({rest.hex()}) at {at:#x}, after its DESYNC command")
        raise FlashError(
            f"after its DESYNC command the image holds {data[at : at + 4].hex()} at {at:#x}, not NOPs or erased flash"
        )


class Flash:
    """`bus` has `read(addr) -> int` and `write(addr, value)` for 32-bit CSRs."""

    def __init__(self, bus, allow_write=False):
        self.bus = bus
        self.allowed = READ_OPCODES | (WRITE_OPCODES if allow_write else set())
        self._woken = False

    # -- SPI ---------------------------------------------------------------------------------------

    def _shift(self, data):
        """Clock up to five bytes out, most significant bit first, and return the bytes that came back."""
        bits = 8 * len(data)
        value = int.from_bytes(data, "big") << (40 - bits)  # SPIMaster shifts from the top of the register
        self.bus.write(SPI_MOSI_HI, value >> 32)
        self.bus.write(SPI_MOSI_LO, value & 0xFFFFFFFF)
        self.bus.write(SPI_CONTROL, bits << 8 | 1)
        while not self.bus.read(SPI_STATUS) & 1:
            pass
        value = self.bus.read(SPI_MISO_HI) << 32 | self.bus.read(SPI_MISO_LO)
        return (value & ((1 << bits) - 1)).to_bytes(len(data), "big")

    def _wake(self):
        # STARTUPE2 does not pass the first three USRCCLKO edges after configuration on to CCLK, so the first
        # transfer reaches the flash three clocks short (on p48 the first RDID after every load read all ones).
        # Spend them with the flash deselected, where clocks mean nothing to it. The SoC resets flash_cs_n to
        # 0, so deselecting is a real step and not a formality.
        if not self._woken:
            self.bus.write(FLASH_CS_N, 1)
            self._shift(b"\xff")
            self._woken = True

    def transaction(self, tx, rx_len=0):
        if tx[0] not in self.allowed:
            kind = "this Flash is read-only" if tx[0] in WRITE_OPCODES else "not an opcode this tool knows"
            raise FlashError(f"opcode {tx[0]:#04x} refused: {kind}")
        self._wake()
        self.bus.write(FLASH_CS_N, 0)
        try:
            out = bytes(tx) + bytes(rx_len)
            back = b"".join(self._shift(out[i : i + SHIFT_BYTES]) for i in range(0, len(out), SHIFT_BYTES))
            return back[len(tx) :]
        finally:
            self.bus.write(FLASH_CS_N, 1)

    # -- reading -----------------------------------------------------------------------------------

    def sfdp_header(self):
        """The first SFDP_HEADER_BYTES of the SFDP space: Read SFDP from address 0, then one byte (8 clocks)
        of dummy."""
        return self.transaction([RSFDP, 0, 0, 0, 0], SFDP_HEADER_BYTES)

    def identify(self):
        rdid = self.transaction([RDID], 6)
        capacity = rdid[2]
        otp = self.transaction([OTPR, 0, 0, 0, 0], UNIQUE_ID_BYTES)
        info = {
            "rdid": rdid.hex(),
            "part": part(rdid),
            "size_bytes": 1 << capacity if 0x10 <= capacity <= 0x20 else None,
            "unique_id": otp.hex(),  # Spansion programs a 128-bit random number here at the factory
            "unique_id_opcode": OTPR,
            "status": self.transaction([RDSR1], 1).hex(),
            "config": self.transaction([RDCR], 1).hex(),
            "quad_enabled": bool(self.transaction([RDCR], 1)[0] & 0x02),
        }
        # A failed SFDP read loses only the SFDP: the IDs above stand, and sfdp_error says why.
        try:
            header = self.sfdp_header()
        except (FlashError, OSError) as e:
            info["sfdp_error"] = f"Read SFDP (0x5a) failed: {str(e) or type(e).__name__}"
        else:
            info["sfdp_header"] = header.hex()
            revision = sfdp_revision(header)
            if revision is None:
                info["sfdp_error"] = f"Read SFDP (0x5a) gave {len(header)} bytes, not {SFDP_HEADER_BYTES}"
            else:
                info["sfdp"] = revision
        return info

    def read(self, addr, length):
        out = bytearray()
        while len(out) < length:
            n = min(READ_CHUNK, length - len(out))
            out += self.transaction([READ4, *(addr + len(out)).to_bytes(4, "big")], n)
        return bytes(out)

    def first_difference(self, addr, data):
        for base in range(0, len(data), READ_CHUNK):
            want = data[base : base + READ_CHUNK]
            got = self.read(addr + base, len(want))
            if got != want:
                return addr + base + next(i for i in range(len(want)) if got[i] != want[i])
        return None

    # -- writing -----------------------------------------------------------------------------------

    def _write_op(self, tx, what):
        self.transaction([WREN])
        self.transaction(tx)
        while True:
            status = self.transaction([RDSR1], 1)[0]
            if not status & SR_WIP:
                break
        if status & (SR_E_ERR | SR_P_ERR):
            self.transaction([CLSR])
            raise FlashError(f"{what} failed: status {status:#04x}")

    def _erase(self, addr, length):
        """Erase the sectors covering the range, then prove they are blank.

        This part overlays its first 128 KiB with 4 KiB parameter sectors. Whether a 64 KiB erase reaches
        them was not something to take on trust, so that region gets 4 KiB erases and everything is read back.
        """
        end = addr + length
        pos = addr
        while pos < end:
            if pos < 32 * PARAM_SECTOR:
                opcode, size = P4E4, PARAM_SECTOR
            else:
                opcode, size = SE4, SECTOR
            base = pos & ~(size - 1)
            self._write_op([opcode, *base.to_bytes(4, "big")], f"erase at {base:#x}")
            if self.read(base, size) != b"\xff" * size:
                raise FlashError(f"sector at {base:#x} is not blank after erase")
            pos = base + size

    def write_image(self, addr, data, idcode, allow_golden=False, progress=lambda done, total: None):
        if WREN not in self.allowed:
            raise FlashError("this Flash is read-only: build it with allow_write=True")
        check_image_for_slot(addr, data, idcode, allow_golden)
        check_image_whole(data)
        self._erase(addr, len(data))
        pos = 0
        while pos < len(data):
            n = min(PAGE, len(data) - pos)  # both slots start on a page boundary, so pages never wrap
            self._write_op([PP4, *(addr + pos).to_bytes(4, "big"), *data[pos : pos + n]], f"program at {addr + pos:#x}")
            pos += n
            progress(pos, len(data))
        bad = self.first_difference(addr, data)
        if bad is not None:
            raise FlashError(f"verify failed at {bad:#x}")


# -- buses ---------------------------------------------------------------------------------------------


BAR0_SIZE = 0x10000  # what is mapped: every CSR this tool and the check use is below it


class Bar0Bus:
    """The SoC's CSRs through a mapping of PCIe BAR0."""

    def __init__(self, mapping):
        self._map = mapping

    def read(self, addr):
        off = addr - CSR_BASE
        return struct.unpack("<I", self._map[off : off + 4])[0]

    def write(self, addr, value):
        off = addr - CSR_BASE
        self._map[off : off + 4] = struct.pack("<I", value)


@contextlib.contextmanager
def open_bar0(bdf, sysfs=None):
    """BAR0 of `bdf` as a Bar0Bus, with memory decoding on for the duration and put back as it was afterwards.

    With no driver bound (litepcie.ko is not loaded on the fleet) the endpoint's COMMAND register has memory
    decoding off, and every BAR read returns all ones: the flash then "identifies" as RDID ffffffffffff.
    Needs root."""
    dev = pathlib.Path(sysfs or SYSFS_PCI) / bdf
    with open(dev / "config", "r+b") as cfg:
        cfg.seek(4)
        command = struct.unpack("<H", cfg.read(2))[0]
        if not command & 0x2:
            cfg.seek(4)
            cfg.write(struct.pack("<H", command | 0x2))
            cfg.flush()
        try:
            fd = os.open(dev / "resource0", os.O_RDWR | os.O_SYNC)
            try:
                mapping = mmap.mmap(fd, BAR0_SIZE, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
            finally:
                os.close(fd)
            try:
                yield Bar0Bus(mapping)
            finally:
                mapping.close()
        finally:
            if not command & 0x2:
                cfg.seek(4)
                cfg.write(struct.pack("<H", command))
                cfg.flush()


class UARTBus:
    """The same CSRs over the UART bridge. Fine for `id`; a full dump would take hours."""

    def __init__(self, port):
        from . import uartbone_link

        self._link = uartbone_link.UARTBoneLink(uartbone_link._serial_opener(port))
        self._link.connect()

    def read(self, addr):
        return self._link.read(addr)[0]

    def write(self, addr, value):
        self._link.write(addr, [value])


def bound_driver(bdf, sysfs=None):
    """The name of the kernel driver bound to `bdf`, or None.

    A bound driver owns BAR0: litepcie.ko claims it at probe. The fleet kernel has CONFIG_STRICT_DEVMEM off, so
    nothing stops a resource0 mapping of a claimed BAR, and two users would drive the same CSRs at once. The
    host tools therefore check this before they map BAR0, and touch nothing when a driver is bound."""
    link = pathlib.Path(sysfs or SYSFS_PCI) / bdf / "driver"
    return os.path.basename(os.readlink(link)) if link.is_symlink() else None


def litepcie_bound_anywhere(sysfs=None):
    """The first PCI device litepcie.ko is bound to, or None. For the UART path, which has no BDF: the bridge
    reaches the same SPI master the driver's flash ioctl drives."""
    root = pathlib.Path(sysfs or SYSFS_PCI)
    if not root.is_dir():
        return None
    return next((d.name for d in sorted(root.iterdir()) if bound_driver(d.name, root) == "litepcie"), None)


def driver_bound_reason(driver):
    what = "litepcie.ko" if driver == "litepcie" else f"the {driver} driver"
    return f"{what} is bound: not checked"


class LockError(Exception):
    """The lock file cannot be opened (another user's file, say)."""


LOCK_OPEN_TRIES = 3  # a lock file that vanishes and reappears more often than this is an error, not a spin


def open_lock(path):
    """A read-only descriptor of the lock file `path`: opened without O_CREAT when it is there (in the sticky
    /run/lock, fs.protected_regular refuses even root an O_CREAT open of another user's file), created 0644
    only when it is not. A symlink is never followed (O_NOFOLLOW) and is a LockError naming it, and the open
    is tried LOCK_OPEN_TRIES times at most. The verify core's core.open_lock does the same; this file stays
    stdlib-only."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    nofollow = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    for _ in range(LOCK_OPEN_TRIES):
        try:
            if os.path.islink(path):  # lstat: a link, dangling or not, is refused before anything opens it
                raise OSError(errno.ELOOP, "is a symlink")
            try:
                return os.open(path, nofollow)
            except FileNotFoundError:
                pass
            try:
                return os.open(path, nofollow | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                continue  # created in between: open that one
        except PermissionError as e:
            try:
                owner = f"uid {os.stat(path).st_uid}"
            except OSError:
                owner = "unknown"
            raise LockError(f"cannot open the lock file {path} (owned by {owner}): {e.strerror}; it should be "
                            "root's: remove it, or reboot") from None  # fmt: skip
        except OSError as e:
            if e.errno != errno.ELOOP:
                raise
            raise LockError(f"the lock file {path} is a symlink, which is never followed: remove it, or "
                            "reboot") from None  # fmt: skip
    raise LockError(f"cannot open the lock file {path}: it was gone, then there, {LOCK_OPEN_TRIES} times over")


def hold_lock(path=LOCK):
    """Take the SoC lock, waiting for whoever has it; the returned file holds it until closed."""
    held = os.fdopen(open_lock(path), "r")
    fcntl.flock(held, fcntl.LOCK_EX)
    return held


def _progress(done, total):
    if done == total or done % (256 * PAGE) == 0:
        print(f"  programmed {done}/{total} bytes", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="fpgas-acorn-flash",
        usage="%(prog)s [options] COMMAND [FILE ADDR]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Read, check or write the Acorn's SPI flash, through the fpgas.online SoC\n"
        "running on it. Prints RESULT: PASS or RESULT: FAIL last.",
        epilog=f"""\
commands:
  id                print the flash's part, size, IDs and SFDP revision as JSON
  dump FILE         read the whole flash into FILE
  verify FILE ADDR  compare the flash at ADDR with FILE
  write FILE ADDR   write FILE at ADDR, then read it back (needs --idcode)

write takes a slot: {OPERATIONAL_ADDR:#x} (operational) or {GOLDEN_ADDR:#x} (golden, which also
needs --i-know-this-writes-golden). Its --idcode is the FPGA's JTAG IDCODE:
0x03636093 (CLE-215+) or 0x03631093 (CLE-101).

examples:
  sudo %(prog)s id
  sudo %(prog)s dump backup.bin
  sudo %(prog)s verify operational.bin 0x400000
  sudo %(prog)s write operational.bin 0x400000 --idcode 0x03636093""",
    )
    parser.add_argument("--bdf", default="0001:01:00.0", help="the SoC's PCIe address (default: %(default)s)")
    parser.add_argument("--uart", metavar="PORT", help="use the UART bridge on PORT instead of PCIe")
    sub = parser.add_subparsers(dest="command", required=True, help=argparse.SUPPRESS)
    sub.add_parser("id")
    sub.add_parser("dump").add_argument("file")
    for name in ("verify", "write"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("addr", type=lambda s: int(s, 0))
    write = sub.choices["write"]
    write.add_argument("--idcode", type=lambda s: int(s, 0), required=True, help="the FPGA's JTAG IDCODE")
    write.add_argument("--i-know-this-writes-golden", action="store_true", help="allow writing the golden slot")
    args = parser.parse_args(argv)

    try:
        lock = hold_lock(LOCK)  # noqa: F841 -- held until main returns
    except LockError as e:
        print(f"error: {e}")
        print("RESULT: FAIL")
        return 1
    driver = ("litepcie" if litepcie_bound_anywhere() else None) if args.uart else bound_driver(args.bdf)
    if driver:
        print(f"error: {driver_bound_reason(driver)}")
        print("RESULT: FAIL")
        return 1
    with contextlib.ExitStack() as stack:
        bus = UARTBus(args.uart) if args.uart else stack.enter_context(open_bar0(args.bdf))
        return _run(args, Flash(bus, allow_write=args.command == "write"))


def _run(args, flash):
    try:
        info = flash.identify()
        if info["size_bytes"] is None:
            raise FlashError(f"flash did not identify itself: RDID {info['rdid']}")
        if args.command == "id":
            print(json.dumps(info, indent=1))
        elif args.command == "dump":
            start = time.monotonic()
            data = flash.read(0, info["size_bytes"])
            with open(args.file, "wb") as f:
                f.write(data)
            print(f"{len(data)} bytes in {time.monotonic() - start:.0f} s, sha256 {hashlib.sha256(data).hexdigest()}")
        else:
            with open(args.file, "rb") as f:
                data = f.read()
            if args.command == "write":
                if not info["quad_enabled"]:
                    raise FlashError("the flash's QUAD bit is clear, and these images are built to load in x4 mode")
                flash.write_image(args.addr, data, args.idcode, args.i_know_this_writes_golden, _progress)
                digest = hashlib.sha256(data).hexdigest()
                print(f"wrote and verified {len(data)} bytes at {args.addr:#x}, sha256 {digest}")
            else:
                bad = flash.first_difference(args.addr, data)
                if bad is not None:
                    raise FlashError(f"verify failed at {bad:#x}")
                print(f"{len(data)} bytes at {args.addr:#x} match {args.file}")
        print("RESULT: PASS")
    except FlashError as e:
        print(f"error: {e}")
        print("RESULT: FAIL")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
