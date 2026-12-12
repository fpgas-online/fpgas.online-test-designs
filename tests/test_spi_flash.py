"""Unit tests for the SPI flash host tool (fpgas_online_verify.boards.acorn.spi_flash, fpgas-acorn-flash).

A fake register bus stands in for the SoC: it models LiteX's 40-bit SPIMaster
CSRs and the separate `flash_cs_n` GPIO, and shifts every transfer through a
model of the Acorn's S25FL256S. The model has the behaviours that make a flash
writer go wrong on the real part:

  * STARTUPE2 swallows the first three clock edges after configuration, so the
    first transfer reaches the flash three clocks short and reads back as ones
    (seen on pi-sw2-p48 after every fresh load, whatever CS did beforehand);
  * the SoC resets `flash_cs_n` to 0, so the flash starts out selected;
  * programming can only clear bits;
  * the first 128 KiB is overlaid by 4 KiB parameter sectors, which a 64 KiB
    sector erase does not touch;
  * nothing is written without WREN, and WIP stays set for a few status reads;
  * it has no SFDP: Read SFDP (5Ah) is not one of its commands, so it answers all ones. `sfdp` set to some
    bytes makes it a part that has, answering from them.

  * after a failed erase or program, WIP stays set with the error bit until CLSR.

Fault switches (`erase_fails_at`, `program_flips_at`, `p_err_at`), and `then`, which
runs a function when a given erase (0x21, 0xDC) or program (0x12) is sent, exist because
a flash that always works tests none of the checking code.
"""

import contextlib
import hashlib
import pathlib
import signal

import pytest
from fpgas_online_verify.boards.acorn import spi_flash as sf

RDID = bytes.fromhex("0102194d0180")
SIZE = 8 << 20  # enough for both slots; the real part is 32 MiB
PARAM_END = 0x20000


class FakeS25FL:
    def __init__(self):
        self.mem = bytearray(b"\xff" * SIZE)
        self.wel = False
        self.busy_polls = 0
        self.sr_errors = 0
        self.opcodes = []
        self.erases = []
        self.erase_fails_at = None
        self.program_flips_at = None
        self.p_err_at = None
        self.then = {}  # (opcode, address) -> function
        self.config = 0x02  # QUAD set
        self.protect = 0  # the block-protect bits of status register 1
        self.sfdp = None
        self._rx = bytearray()
        self._tx = []

    # -- chip select ---------------------------------------------------------------------------

    def select(self):
        self._rx = bytearray()
        self._tx = []

    def deselect(self):
        if self._rx:
            self._execute(bytes(self._rx))
        self._rx = bytearray()

    # -- one byte in, one byte out -------------------------------------------------------------

    def exchange(self, byte):
        self._rx.append(byte)
        if len(self._rx) == 1:
            self.opcodes.append(byte)
        return self._reply(len(self._rx) - 1)

    def _reply(self, index):
        op = self._rx[0]
        if op == 0x9F and index >= 1:
            return RDID[index - 1] if index - 1 < len(RDID) else 0xFF
        if op == 0x05 and index >= 1:
            if self.busy_polls:
                self.busy_polls -= 1
                return 0x03
            return self.sr_errors | (0x01 if self.sr_errors else 0) | self.protect | (0x02 if self.wel else 0)
        if op == 0x35 and index >= 1:
            return self.config
        if op == 0x13 and index >= 5:
            return self.mem[(int.from_bytes(self._rx[1:5], "big") + index - 5) % SIZE]
        if op == 0x4B and index >= 5:
            return 0xA0 + (index - 5) if index - 5 < 16 else 0xFF
        if op == 0x5A and index >= 5 and self.sfdp is not None:  # 3 address bytes, then 8 dummy clocks
            addr = int.from_bytes(self._rx[1:4], "big") + index - 5
            return self.sfdp[addr] if addr < len(self.sfdp) else 0xFF
        return 0xFF

    # -- commands that act when CS rises ---------------------------------------------------------

    def _execute(self, rx):
        op = rx[0]
        if op == 0x06:
            self.wel = True
        elif op == 0x30:
            self.sr_errors = 0
        elif op in (0x21, 0xDC) and self.wel:
            addr = int.from_bytes(rx[1:5], "big")
            self.erases.append((op, addr))
            self.wel = False
            self.busy_polls = 2
            if addr == self.erase_fails_at:
                return
            if op == 0x21 and addr < PARAM_END:
                self.mem[addr & ~0xFFF : (addr & ~0xFFF) + 0x1000] = b"\xff" * 0x1000
            elif op == 0xDC and addr >= PARAM_END:
                self.mem[addr & ~0xFFFF : (addr & ~0xFFFF) + 0x10000] = b"\xff" * 0x10000
            # 0xDC inside the parameter region, or 0x21 outside it: the part does nothing.
        elif op == 0x12 and self.wel:
            addr = int.from_bytes(rx[1:5], "big")
            data = rx[5:]
            assert (addr & 0xFF) + len(data) <= 256, "page program wrapped inside a page"
            self.wel = False
            self.busy_polls = 1
            if addr == self.p_err_at:
                self.sr_errors = 0x40
                return
            for i, b in enumerate(data):
                self.mem[addr + i] &= b
            if self.program_flips_at is not None and addr <= self.program_flips_at < addr + len(data):
                self.mem[self.program_flips_at] ^= 0x01
        if op in (0x21, 0xDC, 0x12):
            self.then.get((op, int.from_bytes(rx[1:5], "big")), lambda: None)()


class FakeBus:
    """The SoC side: SPIMaster(data_width=40) CSRs plus the flash_cs_n GPIO, which resets to 0 (selected)."""

    def __init__(self, flash):
        self.flash = flash
        self.cs_n = 0
        self.mosi = 0
        self.miso = 0
        self.writes = []
        self.swallowed_clocks = 3  # STARTUPE2, once per configuration
        self.identifier = b""
        self.lost = False  # the PCIe link: every read is all ones, and writes go nowhere

    def read(self, addr):
        if self.lost:
            return 0xFFFFFFFF
        if 0xF0000800 <= addr < 0xF0000C00:
            return self.identifier.ljust(256, b"\0")[(addr - 0xF0000800) // 4]
        if addr == sf.SPI_STATUS:
            return 1
        if addr == sf.SPI_MISO_HI:
            return self.miso >> 32
        if addr == sf.SPI_MISO_LO:
            return self.miso & 0xFFFFFFFF
        if addr == sf.FLASH_CS_N:
            return self.cs_n
        raise AssertionError(f"unexpected read of {addr:#x}")

    def write(self, addr, value):
        self.writes.append((addr, value))
        if self.lost:
            return
        if addr == sf.FLASH_CS_N:
            if value and not self.cs_n:
                self.flash.deselect()
            if not value and self.cs_n:
                self.flash.select()
            self.cs_n = value
        elif addr == sf.SPI_MOSI_HI:
            self.mosi = (self.mosi & 0xFFFFFFFF) | value << 32
        elif addr == sf.SPI_MOSI_LO:
            self.mosi = (self.mosi & ~0xFFFFFFFF) | value
        elif addr == sf.SPI_CONTROL:
            bits = value >> 8
            assert value & 1 and bits % 8 == 0 and 8 <= bits <= 40
            if self.swallowed_clocks:
                # The flash gets fewer clocks than the master sent: if it is selected, that transaction is lost.
                self.swallowed_clocks = 0
                if self.cs_n == 0:
                    self.flash.exchange(0xFF)  # something that is not the opcode that was sent
                self.miso = (1 << bits) - 1
                return
            if self.cs_n:
                self.miso = (1 << bits) - 1  # nobody is driving MISO
                return
            out = (self.mosi >> (40 - bits)).to_bytes(bits // 8, "big")  # SPIMaster shifts from the top bit
            self.miso = int.from_bytes(bytes(self.flash.exchange(b) for b in out), "big")
        else:
            raise AssertionError(f"unexpected write to {addr:#x}")


def image(wbstar=0, iprog=False, timer=0x4001FBD0, idcode=0x03636093, size=70000, fill=0x5A):
    """A stand-in for a Vivado .bin: padding, sync word, the header writes a flavour check looks at, one long FDRI
    write of `fill` for the configuration data, and DESYNC."""

    def w(reg, value):
        return (0x30000001 | reg << 13).to_bytes(4, "big") + value.to_bytes(4, "big")

    head = b"\xff" * 48 + bytes.fromhex("aa995566") + w(0x11, timer) + w(0x10, wbstar)
    head += w(0x04, 0xF if iprog else 0x0) + w(0x0C, idcode)
    words = (size - len(head) - 16) // 4
    fdri = bytes.fromhex("30004000") + (0x50000000 | words).to_bytes(4, "big") + bytes([fill]) * (4 * words)
    return (head + fdri + w(0x04, 0xD)).ljust(size, b"\xff")


GOLDEN = image(wbstar=0x400000, iprog=True)
OPERATIONAL = image()


@pytest.fixture
def chip():
    return FakeS25FL()


@pytest.fixture
def bus(chip):
    return FakeBus(chip)


def test_identify_works_straight_after_configuration(bus):
    info = sf.Flash(bus).identify()
    assert info["rdid"] == RDID.hex()
    assert info["size_bytes"] == 32 << 20
    assert info["part"] == "S25FL256S"
    assert info["unique_id"] == bytes(range(0xA0, 0xB0)).hex()
    assert info["quad_enabled"] is True
    assert info["unique_id_opcode"] == 0x4B
    assert bus.cs_n == 1


# An SFDP header as JESD216 lays it out: "SFDP", minor 6, major 1, two parameter headers (NPH 1), access
# protocol FFh; then the first parameter header (the basic table, ID 00h, revision 1.6, 16 DWORDs at 30h).
SFDP_1_6 = b"SFDP" + bytes([0x06, 0x01, 0x01, 0xFF]) + bytes([0x00, 0x06, 0x01, 0x10, 0x30, 0x00, 0x00, 0xFF])


def test_identify_reads_the_sfdp_revision_from_its_header(bus, chip):
    chip.sfdp = SFDP_1_6
    info = sf.Flash(bus).identify()
    assert info["sfdp"] == "1.6"
    assert info["sfdp_header"] == SFDP_1_6[:8].hex()
    assert "sfdp_error" not in info
    assert 0x5A in chip.opcodes


def test_an_s25fl256s_has_no_sfdp_signature_so_its_sfdp_is_none(bus, chip):
    info = sf.Flash(bus).identify()  # the fake S25FL256S answers 5Ah with all ones, as the part does
    assert info["sfdp"] == "none" and info["sfdp_header"] == "ff" * 8


@pytest.mark.parametrize(("header", "revision"), [
    (SFDP_1_6, "1.6"),
    (b"SFDP" + bytes([0x00, 0x01, 0x00, 0xFF]), "1.0"),
    (b"SFDP" + bytes([0x08, 0x01, 0x02, 0xFF]), "1.8"),
    (b"\xff" * 8, "none"),
    (b"\x00" * 8, "none"),
    (b"SFDX" + bytes([0x06, 0x01, 0x01, 0xFF]), "none"),
    (b"SFDP", None),  # a header cut short is not a read, as rpi-hwid's sfdp_summary() has it
    (b"\xff" * 7, None),
    (b"", None),
])  # fmt: skip
def test_the_sfdp_revision_is_major_dot_minor_or_none(header, revision):
    assert sf.sfdp_revision(header) == revision


def test_read_sfdp_sends_a_3_byte_address_and_8_dummy_clocks(bus, chip):
    sent = []
    exchange = chip.exchange
    chip.exchange = lambda byte: sent.append(byte) or exchange(byte)
    chip.sfdp = SFDP_1_6
    flash = sf.Flash(bus)
    flash._wake()
    sent.clear()
    assert flash.sfdp_header() == SFDP_1_6[:8]
    assert sent[:5] == [0x5A, 0, 0, 0, 0] and len(sent) == 5 + 8


class SfdpFails(FakeBus):
    """A bus whose SPI master stops answering during Read SFDP (as a UART link that drops would)."""

    def write(self, addr, value):
        super().write(addr, value)
        if addr == sf.SPI_CONTROL and self.flash.opcodes and self.flash.opcodes[-1] == 0x5A:
            raise OSError("the link stopped answering")


def test_a_failed_sfdp_read_is_an_sfdp_error_and_the_ids_stand(chip):
    info = sf.Flash(SfdpFails(chip)).identify()
    assert info["sfdp_error"] == "Read SFDP (0x5a) failed: the link stopped answering"
    assert "sfdp" not in info and info["rdid"] == RDID.hex() and info["part"] == "S25FL256S"


def test_a_header_cut_short_is_an_sfdp_error_and_the_ids_stand(bus, monkeypatch):
    monkeypatch.setattr(sf.Flash, "sfdp_header", lambda flash: b"SFDP")
    info = sf.Flash(bus).identify()
    assert info["sfdp_error"] == "Read SFDP (0x5a) gave 4 bytes, not 8"
    assert "sfdp" not in info and info["sfdp_header"] == b"SFDP".hex() and info["part"] == "S25FL256S"


def test_read_sfdp_is_a_read_opcode():
    assert sf.RSFDP == 0x5A and sf.RSFDP in sf.READ_OPCODES and sf.RSFDP not in sf.WRITE_OPCODES


@pytest.mark.parametrize(
    ("rdid", "part"),
    [
        ("0102194d0180", "S25FL256S"),  # byte 5: 4 KB parameter sectors; byte 6: FL-S
        ("0102194d0080", "S25FL256S"),  # byte 5: uniform 256 KB sectors; the same part
        ("0102194d0181", "S25FS256S"),  # the same three bytes as an S25FL256S: byte 6 tells them apart
        ("0102194d0081", "S25FS256S"),
        ("0102194d0182", "S25Fx256S"),  # a family ID not known: the family's name, from bytes 1-3
        ("010219", "S25Fx256S"),  # only three bytes
        ("010220", "S25FL512S"),
        ("ef4018000000", "unknown"),
    ],
)
def test_the_part_is_named_from_the_family_id_in_rdid_byte_6(rdid, part):
    assert sf.part(bytes.fromhex(rdid)) == part


def test_read_spans_shifts_and_uses_four_byte_addresses(bus, chip):
    chip.mem[0x41FFFE:0x420009] = bytes(range(11))
    assert sf.Flash(bus).read(0x41FFFE, 11) == bytes(range(11))


def test_a_read_only_flash_never_sends_a_writing_opcode(bus, chip):
    flash = sf.Flash(bus)
    with pytest.raises(sf.FlashError, match="read-only"):
        flash.write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)
    assert not set(chip.opcodes) & {0x06, 0x12, 0x21, 0xDC, 0x01, 0xC7, 0x60}


def test_write_operational_erases_only_its_own_sectors_programs_and_verifies(bus, chip):
    chip.mem[0x3F0000:0x400000] = b"\x11" * 0x10000  # the golden slot's last sector
    chip.mem[0x400000:0x420000] = b"\x00" * 0x20000
    chip.mem[0x420000] = 0x77  # first byte past the sectors this image needs
    sf.Flash(bus, allow_write=True).write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)
    assert chip.mem[0x400000 : 0x400000 + len(OPERATIONAL)] == OPERATIONAL
    assert chip.mem[0x3F0000:0x400000] == b"\x11" * 0x10000
    assert chip.mem[0x420000] == 0x77
    assert chip.erases == [(0xDC, 0x400000), (0xDC, 0x410000)]
    assert bus.cs_n == 1


def test_golden_needs_the_flag_and_uses_4k_erases_in_the_parameter_region(bus, chip):
    chip.mem[0:0x30000] = b"\x00" * 0x30000
    flash = sf.Flash(bus, allow_write=True)
    with pytest.raises(sf.FlashError, match="golden"):
        flash.write_image(sf.GOLDEN_ADDR, GOLDEN, idcode=0x03636093)
    assert chip.erases == []
    big = image(wbstar=0x400000, iprog=True, size=0x28000)  # crosses out of the parameter region
    flash.write_image(sf.GOLDEN_ADDR, big, idcode=0x03636093, allow_golden=True)
    assert chip.mem[: len(big)] == big
    assert chip.erases == [(0x21, a) for a in range(0, PARAM_END, 0x1000)] + [(0xDC, 0x20000)]


@pytest.mark.parametrize(
    ("addr", "data", "kwargs", "why"),
    [
        (sf.OPERATIONAL_ADDR, GOLDEN, {}, "chain-loads"),
        (sf.GOLDEN_ADDR, OPERATIONAL, {"allow_golden": True}, "does not chain-load"),
        (sf.OPERATIONAL_ADDR, image(timer=0), {}, "watchdog"),
        (sf.OPERATIONAL_ADDR, image(idcode=0x03631093), {}, "IDCODE"),
        (sf.OPERATIONAL_ADDR, b"\x00" * 4096, {}, "sync word"),
        (sf.OPERATIONAL_ADDR, image(size=(4 << 20) + 1), {}, "does not fit"),
        (0x123456, OPERATIONAL, {}, "slot"),
    ],
)
def test_an_image_that_does_not_belong_in_the_slot_is_refused_before_any_erase(bus, chip, addr, data, kwargs, why):
    with pytest.raises(sf.FlashError, match=why):
        sf.Flash(bus, allow_write=True).write_image(addr, data, idcode=0x03636093, **kwargs)
    assert chip.erases == []
    assert 0x06 not in chip.opcodes


def test_an_erase_that_leaves_data_behind_is_caught_before_programming(bus, chip):
    chip.mem[0x410000:0x420000] = b"\x00" * 0x10000
    chip.erase_fails_at = 0x410000
    with pytest.raises(sf.FlashError, match="not blank after erase"):
        sf.Flash(bus, allow_write=True).write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)
    assert 0x12 not in chip.opcodes


def test_a_bit_that_programs_wrong_fails_the_final_verify(bus, chip):
    chip.program_flips_at = 0x400000 + 12345
    with pytest.raises(sf.FlashError, match=r"verify failed at 0x403039"):
        sf.Flash(bus, allow_write=True).write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)


def test_a_program_error_flag_is_reported_and_cleared(bus, chip):
    chip.p_err_at = 0x400100
    with pytest.raises(sf.FlashError, match="status 0x41"):
        sf.Flash(bus, allow_write=True).write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)
    assert chip.opcodes[-1] == 0x30
    assert bus.cs_n == 1


def test_image_info_reads_the_multiboot_header():
    info = sf.image_info(GOLDEN)
    assert (info["wbstar"], info["iprog"], info["watchdog"], info["idcode"]) == (0x400000, True, True, 0x03636093)
    info = sf.image_info(OPERATIONAL)
    assert (info["wbstar"], info["iprog"], info["watchdog"]) == (0, False, True)


# -- a driver holds BAR0 -------------------------------------------------------------------------------


def _pci(tmp_path, bdf="0001:01:00.0", driver=None):
    root = tmp_path / "devices"
    (root / bdf).mkdir(parents=True)
    if driver:
        (tmp_path / "drivers" / driver).mkdir(parents=True)
        (root / bdf / "driver").symlink_to(tmp_path / "drivers" / driver)
    return root


def test_bound_driver_names_the_driver_or_none(tmp_path):
    assert sf.bound_driver("0001:01:00.0", _pci(tmp_path / "a")) is None
    assert sf.bound_driver("0001:01:00.0", _pci(tmp_path / "b", driver="litepcie")) == "litepcie"


def test_the_flash_tool_refuses_a_board_litepcie_holds_before_mapping_bar0(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sf, "SYSFS_PCI", str(_pci(tmp_path, driver="litepcie")))
    monkeypatch.setattr(sf, "LOCK", str(tmp_path / "lock"))

    def no_bar0(bdf, sysfs=None):
        raise AssertionError("BAR0 belongs to litepcie.ko")

    monkeypatch.setattr(sf, "open_bar0", no_bar0)
    assert sf.main(["--bdf", "0001:01:00.0", "id"]) == 1
    out = capsys.readouterr().out
    assert "error: litepcie.ko is bound: not checked" in out
    assert "RESULT: FAIL" in out


def test_the_uart_path_is_refused_too_while_litepcie_is_bound(tmp_path, monkeypatch, capsys):
    """Over UART the bridge reaches the same SPI master that litepcie.ko's flash ioctl drives."""
    monkeypatch.setattr(sf, "SYSFS_PCI", str(_pci(tmp_path, driver="litepcie")))
    monkeypatch.setattr(sf, "LOCK", str(tmp_path / "lock"))

    def no_uart(port):
        raise AssertionError("the SoC's SPI master belongs to litepcie.ko")

    monkeypatch.setattr(sf, "UARTBus", no_uart)
    assert sf.main(["--uart", "/dev/ttyAMA0", "id"]) == 1
    assert "error: litepcie.ko is bound: not checked" in capsys.readouterr().out


def test_the_uart_path_is_fine_on_a_host_without_pci(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "SYSFS_PCI", str(tmp_path / "no-pci"))
    assert sf.litepcie_bound_anywhere() is None


def _bar0_sysfs(tmp_path, command):
    dev = tmp_path / "0001:01:00.0"
    dev.mkdir(parents=True)
    config = bytearray(64)
    config[4:6] = command.to_bytes(2, "little")
    (dev / "config").write_bytes(config)
    (dev / "resource0").write_bytes(b"\xff" * sf.BAR0_SIZE)  # what an unanswered read gives
    return dev


def test_the_flash_tool_turns_memory_decoding_on_for_bar0_and_back_off_after(tmp_path, monkeypatch, capsys):
    """With no driver bound, memory decoding is off and every BAR0 read is all ones ("RDID ffffffffffff"): the tool
    turns it on as the check does (open_bar0), and puts it back. Here resource0 is a plain file of all ones, so the
    flash does not identify itself, but the decoding bit is seen on while BAR0 is read."""
    dev = _bar0_sysfs(tmp_path / "devices", 0x0000)
    monkeypatch.setattr(sf, "SYSFS_PCI", str(tmp_path / "devices"))
    monkeypatch.setattr(sf, "LOCK", str(tmp_path / "lock"))
    seen = []
    real = sf.Bar0Bus.read

    def read(self, addr):
        seen.append(int.from_bytes((dev / "config").read_bytes()[4:6], "little"))
        return real(self, addr)

    monkeypatch.setattr(sf.Bar0Bus, "read", read)
    assert sf.main(["--bdf", "0001:01:00.0", "id"]) == 1
    assert seen and all(c & 0x2 for c in seen)
    assert int.from_bytes((dev / "config").read_bytes()[4:6], "little") == 0x0000
    assert "flash did not identify itself" in capsys.readouterr().out


# -- lock files ------------------------------------------------------------------------------------------------


class Opens:
    """Wraps os.open: records each (path, flags), and can refuse with EACCES as fs.protected_regular does."""

    def __init__(self, monkeypatch, module, refuse=False):
        self.calls, self.refuse, self.real = [], refuse, module.os.open
        monkeypatch.setattr(module.os, "open", self)

    def __call__(self, path, flags, mode=0o777):
        self.calls.append((str(path), flags))
        if self.refuse:
            raise PermissionError(13, "Permission denied", str(path))
        return self.real(path, flags, mode)


def test_an_existing_lock_file_is_opened_without_o_creat(tmp_path, monkeypatch):
    import os

    lock = tmp_path / "board.lock"
    lock.write_text("")
    opens = Opens(monkeypatch, sf)
    sf.hold_lock(str(lock)).close()
    assert opens.calls and all(not flags & os.O_CREAT for _, flags in opens.calls)
    assert all(not flags & (os.O_WRONLY | os.O_RDWR | os.O_TRUNC) for _, flags in opens.calls)


def test_a_missing_lock_file_is_created_0644_with_o_excl(tmp_path, monkeypatch):
    import os

    old = os.umask(0o022)
    try:
        lock = tmp_path / "run" / "board.lock"
        opens = Opens(monkeypatch, sf)
        sf.hold_lock(str(lock)).close()
    finally:
        os.umask(old)
    assert (lock.stat().st_mode & 0o777) == 0o644
    created = [flags for _, flags in opens.calls if flags & os.O_CREAT]
    assert created and all(flags & os.O_EXCL for flags in created)


def test_a_lock_file_that_cannot_be_opened_is_a_clear_error(tmp_path, monkeypatch):
    lock = tmp_path / "board.lock"
    lock.write_text("")
    Opens(monkeypatch, sf, refuse=True)
    with pytest.raises(sf.LockError) as refused:
        sf.hold_lock(str(lock)).close()
    assert str(lock) in str(refused.value) and "owned by" in str(refused.value)


def test_fpgas_acorn_flash_says_why_it_cannot_take_the_lock(tmp_path, monkeypatch, capsys):
    lock = tmp_path / "lock"
    lock.write_text("")
    monkeypatch.setattr(sf, "LOCK", str(lock))
    Opens(monkeypatch, sf, refuse=True)
    assert sf.main(["id"]) == 1
    out = capsys.readouterr().out
    assert f"cannot open the lock file {lock}" in out and "RESULT: FAIL" in out


# -- the SoC lock file ------------------------------------------------------------------------------------------


def test_a_normal_soc_lock_file_is_opened(tmp_path):
    lock = tmp_path / "acorn.lock"
    lock.write_text("")
    sf.hold_lock(str(lock)).close()
    assert lock.is_file() and not lock.is_symlink()


@pytest.mark.parametrize("target", ["dangling", "real"])
def test_a_soc_lock_file_that_is_a_symlink_is_refused_and_named(tmp_path, target):
    # A dangling link spun fpgas-acorn-flash for ever (ENOENT, then EEXIST); a link is never followed.
    real = tmp_path / "elsewhere"
    if target == "real":
        real.write_text("keep")
    lock = tmp_path / "acorn.lock"
    lock.symlink_to(real)
    with pytest.raises(sf.LockError, match="symlink") as refused:
        sf.hold_lock(str(lock))
    assert str(lock) in str(refused.value)
    assert lock.is_symlink() and (real.read_text() == "keep" if target == "real" else not real.exists())


def test_a_soc_lock_file_that_keeps_vanishing_is_an_error_not_a_spin(tmp_path, monkeypatch):
    import os

    calls = []

    def racing(path, flags, mode=0o777):  # gone for the plain open, there for the create: every time
        calls.append(flags)
        raise FileExistsError(17, "File exists") if flags & os.O_CREAT else FileNotFoundError(2, "No such file")

    monkeypatch.setattr(sf.os, "open", racing)
    with pytest.raises(sf.LockError, match="gone, then there"):
        sf.open_lock(str(tmp_path / "acorn.lock"))
    assert len(calls) == 2 * sf.LOCK_OPEN_TRIES and all(flags & os.O_NOFOLLOW for flags in calls)


# -- the wait for the flash --------------------------------------------------------------------------------------


def test_a_flash_that_stays_busy_is_an_error_and_not_an_endless_wait(bus, chip, monkeypatch):
    monkeypatch.setattr(sf, "ERASE_TIMEOUT", 0.05)

    def hang():
        chip.busy_polls = 1 << 60

    chip.then = {(0xDC, 0x410000): hang}
    with pytest.raises(sf.FlashError, match=r"erase at 0x410000: the flash is still busy after 0\.05 s"):
        sf.Flash(bus, allow_write=True).write_image(sf.OPERATIONAL_ADDR, OPERATIONAL, idcode=0x03636093)


def test_the_waits_are_longer_than_the_datasheets_longest_times():
    assert sf.ERASE_TIMEOUT >= 2 * 0.65 and sf.PROGRAM_TIMEOUT >= 2 * 750e-6


def test_a_pi_that_stalls_past_the_limit_asks_the_flash_once_more_before_it_gives_up(bus, chip, monkeypatch):
    """The stall comes between the flash's answer "busy" and the look at the clock."""
    now = [0]
    monkeypatch.setattr(sf.time, "monotonic", lambda: now[0])
    chip.then = {(0x21, 0): lambda: setattr(chip, "busy_polls", 1)}
    flash = sf.Flash(bus, allow_write=True)
    real = flash._status

    def stalls():
        status = real()
        now[0] = 1000
        return status

    monkeypatch.setattr(flash, "_status", stalls)
    flash._write_op([0x21, 0, 0, 0, 0], "erase at 0x0", sf.ERASE_TIMEOUT)
    assert chip.erases == [(0x21, 0)]


# -- restore: a whole-flash dump put back --------------------------------------------------------------------

WHOLE = 0x50000  # a small flash: both sector sizes, and something after the two slots
IDCODE = 0x03636093
FLAG = "--i-know-this-replaces-the-whole-flash"
IDENTIFIER = b"fpgas-online Acorn PCIe SoC cle-215+ 2026-09-21 14:23:32"


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(sf, "SLOT_SIZE", 0x20000)
    monkeypatch.setattr(sf, "OPERATIONAL_ADDR", 0x20000)


def factory_dump():
    """What `dump` gives of a card as it was sold: a design of its own at 0x0 that our slot checks would refuse."""
    dump = bytearray(b"\xff" * WHOLE)
    dump[: len(OPERATIONAL)] = OPERATIONAL
    dump[0x41200:0x41300] = bytes(256)  # outside both slots, and a page of zeros
    dump[0x41334] = 0x42
    return bytes(dump)


def two_designs(second=OPERATIONAL):
    """A dump whose design at 0x0 jumps to another one, as SQRL's CLE-215+ image does."""
    dump = bytearray(b"\xff" * WHOLE)
    first = image(wbstar=0x28000, iprog=True)
    dump[: len(first)] = first
    dump[0x28000 : 0x28000 + len(second)] = second
    return bytes(dump)


def cut(dump, at, fill):
    return dump[:at] + bytes([fill]) * (len(dump) - at)


def test_restore_writes_the_dump_over_the_whole_flash(bus, chip, small):
    chip.mem[0:WHOLE] = b"\x00" * WHOLE
    chip.mem[WHOLE] = 0x77
    seen = []
    sf.Flash(bus, allow_write=True).restore(factory_dump(), WHOLE, IDCODE, True, lambda *a: seen.append(a))
    assert chip.mem[:WHOLE] == factory_dump()
    assert chip.mem[WHOLE] == 0x77
    assert chip.erases == [(0xDC, 0x40000), (0xDC, 0x20000), (0xDC, 0x30000)] + [
        (0x21, a) for a in range(0, PARAM_END, 0x1000)
    ]
    assert chip.opcodes.count(0x12) == len(OPERATIONAL) // 256 + 1 + 2  # blank pages are not programmed
    ends = [(where, what) for where, what, done, total in seen if done == total]
    parts = ("after the slots (0x40000)", "operational slot (0x20000)", "golden slot (0x0)")
    assert ends == [(where, what) for where in parts for what in ("erased", "programmed", "read back")]


def test_the_old_golden_image_stays_until_all_else_is_written_and_read_back(bus, chip, small):
    chip.mem[0:WHOLE] = b"\x11" * WHOLE
    held = []
    chip.then = {
        (0xDC, 0x20000): lambda: held.append((bytes(chip.mem[0x40000:WHOLE]), bytes(chip.mem[:0x20000]))),
        (0x21, 0x0): lambda: held.append((bytes(chip.mem[0x20000:WHOLE]), bytes(chip.mem[0x1000:0x20000]))),
    }
    dump = two_designs()
    sf.Flash(bus, allow_write=True).restore(dump, WHOLE, IDCODE, True)
    assert held == [(dump[0x40000:], b"\x11" * 0x20000), (dump[0x20000:], b"\x11" * 0x1F000)]


@pytest.mark.parametrize(
    ("data", "allow", "why"),
    [
        (factory_dump()[:-1], True, "not a dump of this whole flash"),
        (factory_dump() + b"\xff", True, "not a dump of this whole flash"),
        (image(idcode=0x03631093, size=WHOLE), True, "IDCODE 0x03631093, not this part's 0x03636093"),
        (b"\xff" * WHOLE, True, "at 0x0 in the file: no bitstream sync word"),
        (cut(factory_dump(), 0x2000, 0xFF), True, "bitstream at 0x0 in the file breaks off"),
        (cut(factory_dump(), 0x2000, 0x00), True, "bitstream at 0x0 in the file breaks off"),
        (cut(factory_dump(), len(OPERATIONAL) - 8, 0xFF), True, "breaks off at 0x11168"),
        (cut(two_designs(), 0x28000, 0xFF), True, "at 0x28000 in the file: no bitstream sync word"),
        (cut(two_designs(), 0x2A000, 0xFF), True, "bitstream at 0x28000 in the file breaks off"),
        (two_designs(image(idcode=0x03631093)), True, "at 0x28000 in the file has IDCODE 0x03631093"),
        (factory_dump(), False, "golden and operational images both.*JTAG is the only way back.*" + FLAG),
    ],
    ids=lambda v: v if isinstance(v, str) else "",  # not the 320 KiB of the file
)
def test_restore_refuses_before_any_erase(bus, chip, small, data, allow, why):
    with pytest.raises(sf.FlashError, match=why):
        sf.Flash(bus, allow_write=True).restore(data, WHOLE, IDCODE, allow)
    assert chip.erases == []
    assert 0x06 not in chip.opcodes


def test_a_bitstream_in_many_packets_is_followed_to_its_end():
    """A compressed one, as SQRL's are: short type-1 FDRI writes as well as long type-2 ones, and NOPs between."""
    data = image(size=400)
    packets = bytes.fromhex("20000000 30004002 11111111 22222222 30002001 00000000 20000000")
    whole = data[:84] + packets + data[84:]
    sf.check_bitstream_whole(whole, 0)
    with pytest.raises(sf.FlashError, match="breaks off"):
        sf.check_bitstream_whole(whole[:-8], 0)  # the file ends before DESYNC


@pytest.mark.parametrize("bit", [0x04, 0x08, 0x10])
def test_restore_refuses_a_flash_with_any_block_protect_bit_set(bus, chip, small, bit):
    chip.protect = bit
    with pytest.raises(sf.FlashError, match="block-protect bits set"):
        sf.Flash(bus, allow_write=True).restore(factory_dump(), WHOLE, IDCODE, True)
    assert 0x06 not in chip.opcodes


def test_restore_on_a_read_only_flash_writes_nothing(bus, chip, small):
    with pytest.raises(sf.FlashError, match="read-only"):
        sf.Flash(bus).restore(factory_dump(), WHOLE, IDCODE, True)
    assert 0x06 not in chip.opcodes


def test_a_wrong_byte_outside_the_slots_fails_the_restore(bus, chip, small):
    chip.program_flips_at = 0x41334
    with pytest.raises(sf.FlashError, match="verify failed at 0x41334"):
        sf.Flash(bus, allow_write=True).restore(factory_dump(), WHOLE, IDCODE, True)


def test_a_wrong_byte_where_the_dump_is_blank_fails_the_restore(bus, chip, small):
    def disturb():  # after the erase and its blank check
        chip.mem[0x3F123] = 0

    chip.then = {(0x12, 0x28000): disturb}
    with pytest.raises(sf.FlashError, match="verify failed at 0x3f123"):
        sf.Flash(bus, allow_write=True).restore(two_designs(image(size=4000)), WHOLE, IDCODE, True)


# -- the restore command -------------------------------------------------------------------------------------


def _cli(monkeypatch, tmp_path, bus, *argv):
    monkeypatch.setattr(sf, "LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(sf, "bound_driver", lambda bdf: None)
    monkeypatch.setattr(sf, "open_bar0", lambda bdf: contextlib.nullcontext(bus))
    real = sf.Flash.identify
    monkeypatch.setattr(sf.Flash, "identify", lambda self: {**real(self), "size_bytes": WHOLE})
    return sf.main(list(argv))


@pytest.fixture
def restore(bus, chip, small, tmp_path, monkeypatch, capsys):
    """Runs the restore command on a converted card, and gives its exit status and what it printed."""
    bus.identifier = IDENTIFIER
    chip.mem[0 : len(GOLDEN)] = GOLDEN.replace(b"\x00\x40\x00\x00", b"\x00\x02\x00\x00", 1)
    chip.mem[0x20000 : 0x20000 + len(OPERATIONAL)] = OPERATIONAL
    file = tmp_path / "factory.bin"
    file.write_bytes(factory_dump())
    sha256 = hashlib.sha256(factory_dump()).hexdigest()

    def run(sha256=sha256, idcode="0x03636093", flags=(FLAG,)):
        argv = ["restore", str(file), "--sha256", sha256, "--idcode", idcode, *flags]
        return _cli(monkeypatch, tmp_path, bus, *argv), capsys.readouterr().out

    return run


def test_the_command_restores_what_dump_saved(bus, chip, restore, tmp_path, monkeypatch):
    converted = bytes(chip.mem)
    chip.mem[0:WHOLE] = factory_dump()
    assert _cli(monkeypatch, tmp_path, bus, "dump", str(tmp_path / "factory.bin")) == 0
    chip.mem[:] = converted
    assert restore()[0] == 0
    assert chip.mem[:WHOLE] == factory_dump()


def test_the_help_page_shows_the_help_the_tool_prints(monkeypatch, capsys):
    """docs/verify/help.md, from the commands on: the lines before are argparse's, which differ between Pythons."""
    monkeypatch.setenv("NO_COLOR", "1")
    with pytest.raises(SystemExit):
        sf.main(["--help"])
    out = capsys.readouterr().out
    page = (pathlib.Path(__file__).resolve().parents[1] / "docs/verify/help.md").read_text()
    assert out[out.index("\ncommands:\n") :] + "```\n" in page


def test_a_link_lost_half_way_through_a_dump_is_no_pass_and_leaves_no_file(bus, chip, tmp_path, monkeypatch, capsys):
    """What is read after that is all ones, as a blank flash is: a dump to restore from later must not end so."""
    chip.mem[0:WHOLE] = factory_dump()
    real = sf.Flash.transaction

    def transaction(self, tx, *args):
        if tx[0] == sf.READ4 and int.from_bytes(bytes(tx[1:5]), "big") >= WHOLE // 2:
            bus.lost = True
        return real(self, tx, *args)

    monkeypatch.setattr(sf.Flash, "transaction", transaction)
    file = tmp_path / "factory.bin"
    assert _cli(monkeypatch, tmp_path, bus, "dump", str(file)) == 1
    out = capsys.readouterr().out
    assert "the flash does not answer" in out and out.endswith("RESULT: FAIL\n") and not file.exists()


def test_the_command_says_what_each_slot_held_before_and_holds_after(restore):
    status, out = restore()
    assert status == 0 and out.endswith("RESULT: PASS\n")
    assert "before, golden slot (0x0): bitstream for IDCODE 0x03636093, chain-loads 0x20000, sha256" in out
    assert "before, operational slot (0x20000): bitstream for IDCODE 0x03636093, sha256" in out
    assert "after, golden slot (0x0): bitstream for IDCODE 0x03636093, sha256" in out
    assert "after, operational slot (0x20000): blank, sha256" in out
    assert "  golden slot (0x0): erased 131072/131072 bytes" in out
    assert "NOT checked" not in out


def test_the_after_lines_are_read_from_the_flash(monkeypatch, restore):
    monkeypatch.setattr(sf.Flash, "restore", lambda *args: None)
    _, out = restore()
    assert "after, golden slot (0x0): bitstream for IDCODE 0x03636093, chain-loads 0x20000, sha256" in out


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"flags": ()}, "JTAG is the only way back"),
        ({"sha256": "0" * 64}, "factory.bin has sha256 "),
        ({"idcode": "0x03631093"}, "IDCODE 0x03636093, not this part's 0x03631093"),
    ],
)
def test_the_command_refuses_before_any_erase_and_says_nothing_changed(chip, restore, given, why):
    status, out = restore(**given)
    assert status == 1 and why in out and out.endswith("this run changed nothing on the card\nRESULT: FAIL\n")
    assert 0x06 not in chip.opcodes


def test_the_command_refuses_a_flash_whose_quad_bit_is_clear(chip, restore):
    chip.config = 0x00
    status, out = restore()
    assert status == 1 and "QUAD bit is clear" in out and 0x06 not in chip.opcodes


def test_the_command_needs_the_sha256(capsys):
    with pytest.raises(SystemExit):
        sf.main(["restore", "factory.bin", "--idcode", "0x03636093", FLAG])
    assert "--sha256" in capsys.readouterr().err


def test_the_idcode_is_compared_with_the_card_the_running_design_is_for(bus, chip, restore):
    bus.identifier = IDENTIFIER.replace(b"cle-215+", b"cle-101")
    status, out = restore()
    assert status == 1 and "this card is a cle-101, IDCODE 0x03631093, not 0x03636093" in out
    assert 0x06 not in chip.opcodes


def test_a_running_design_that_names_no_card_is_said_so(bus, restore):
    bus.identifier = b"LiteX SoC"
    status, out = restore()
    assert status == 0 and "--idcode is NOT checked against the card" in out


STOPPED_FIRST = (
    "after the slots (0x40000): incomplete",
    "operational slot (0x20000): not touched by this run",
    "golden slot (0x0): not touched by this run",
)
STOPPED_LAST = (
    "after the slots (0x40000): the dump's, checked",
    "operational slot (0x20000): the dump's, checked",
    "golden slot (0x0): incomplete",
)


def _says_the_flash_is_incomplete(out, parts):
    assert "THE FLASH IS INCOMPLETE. DO NOT CUT THE POWER OR RESTART THE PI." in out
    assert "Run the same command again now" in out
    assert all(f"  {part}\n" in out for part in parts)
    assert "this run changed nothing on the card" not in out and out.endswith("RESULT: FAIL\n")


def test_a_program_error_half_way_says_what_state_the_card_is_in(chip, restore):
    chip.p_err_at = 0x5000
    status, out = restore()
    assert status == 1 and "error: program at 0x5000 failed: status 0x41" in out
    _says_the_flash_is_incomplete(out, STOPPED_LAST)
    chip.p_err_at = None
    assert restore()[0] == 0 and chip.mem[:WHOLE] == factory_dump()


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
def test_a_stop_half_way_says_what_state_the_card_is_in(chip, restore, monkeypatch, sent):
    before = signal.getsignal(sent)
    half_way = sf.half_way

    def stopped_again(*args):  # a second Ctrl-C does not cut the report short
        signal.raise_signal(sent)
        return half_way(*args)

    monkeypatch.setattr(sf, "half_way", stopped_again)
    chip.then = {(0xDC, 0x40000): lambda: signal.raise_signal(sent)}
    status, out = restore()
    assert status == 1 and f"error: stopped by {sent.name}" in out
    _says_the_flash_is_incomplete(out, STOPPED_FIRST)
    assert signal.getsignal(sent) is before


def test_a_stop_before_the_first_erase_says_nothing_changed(monkeypatch, restore):
    monkeypatch.setattr(sf, "_print_slots", lambda *args: signal.raise_signal(signal.SIGINT))
    status, out = restore()
    assert status == 1
    assert out.endswith("error: stopped by SIGINT\nthis run changed nothing on the card\nRESULT: FAIL\n")


def test_any_other_error_half_way_says_what_state_the_card_is_in(chip, restore):
    def fail():
        raise OSError("the UART bridge stopped answering")

    chip.then = {(0x21, 0x3000): fail}
    status, out = restore()
    assert status == 1 and "error: the UART bridge stopped answering" in out
    _says_the_flash_is_incomplete(out, STOPPED_LAST)


@pytest.mark.parametrize("at", [(0x21, 0x3000), (0x12, 0x4000)])
def test_a_lost_pcie_link_ends_the_restore(bus, chip, restore, at):
    chip.then = {at: lambda: setattr(bus, "lost", True)}
    status, out = restore()
    assert status == 1 and "the flash does not answer (status 0xff)" in out
    _says_the_flash_is_incomplete(out, STOPPED_LAST)


def test_a_link_lost_while_the_blank_end_is_read_back_is_not_a_pass(bus, chip, small):
    """A lost link reads as all ones, as a blank flash does."""

    def lose(where, what, done, total):
        if where.startswith("golden") and what == "read back":  # all but the blank end
            bus.lost = True

    with pytest.raises(sf.FlashError, match="does not answer"):
        sf.Flash(bus, allow_write=True).restore(two_designs(), WHOLE, IDCODE, True, lose)


COMPLETE = "The restore itself is complete: every part was written and read back."


def _when(monkeypatch, when, act):
    """`act` while the `when` ("before" or "after") slots are read."""
    real = sf._print_slots

    def look(now, read):
        if now == when:
            act()
        real(now, read)

    monkeypatch.setattr(sf, "_print_slots", look)


def test_a_link_lost_after_the_restore_is_no_pass_and_no_blank_slot(bus, restore, monkeypatch):
    _when(monkeypatch, "after", lambda: setattr(bus, "lost", True))
    status, out = restore()
    assert status == 1 and "the flash does not answer (status 0xff)" in out and COMPLETE in out
    assert "\nafter, " not in out and "INCOMPLETE" not in out and out.endswith("RESULT: FAIL\n")


def test_a_link_lost_before_the_restore_is_no_blank_slot(bus, restore, monkeypatch):
    _when(monkeypatch, "before", lambda: setattr(bus, "lost", True))
    status, out = restore()
    assert status == 1 and "\nbefore, " not in out
    assert out.endswith("this run changed nothing on the card\nRESULT: FAIL\n")


def test_a_port_that_fails_before_the_first_erase_is_a_plain_failure(chip, restore, monkeypatch):
    def fail(*args):
        raise OSError("the UART port is gone")

    monkeypatch.setattr(sf.Flash, "_replace", fail)
    status, out = restore()
    assert status == 1 and chip.erases == []
    assert out.endswith("error: the UART port is gone\nthis run changed nothing on the card\nRESULT: FAIL\n")


def test_a_stop_after_the_restore_says_that_it_is_complete(chip, restore, monkeypatch):
    _when(monkeypatch, "after", lambda: signal.raise_signal(signal.SIGTERM))
    status, out = restore()
    assert status == 1 and "error: stopped by SIGTERM" in out and COMPLETE in out and "INCOMPLETE" not in out
    assert chip.mem[:WHOLE] == factory_dump()


@pytest.mark.parametrize("part", [0, 1, 2])
def test_a_stop_between_two_parts_says_what_state_the_card_is_in(restore, monkeypatch, part):
    """A signal can arrive when one part is done and the next has not begun."""
    real, calls = sf.Flash._replace, []

    def stopped_first(self, *args):
        calls.append(args)
        if len(calls) == part + 1:
            signal.raise_signal(signal.SIGINT)
        return real(self, *args)

    monkeypatch.setattr(sf.Flash, "_replace", stopped_first)
    status, out = restore()
    assert status == 1 and "error: stopped by SIGINT" in out
    if part:
        states = ["the dump's, checked"] * part + ["incomplete"] + ["not touched by this run"] * (2 - part)
        names = ("after the slots (0x40000)", "operational slot (0x20000)", "golden slot (0x0)")
        _says_the_flash_is_incomplete(out, [f"{n}: {s}" for n, s in zip(names, states, strict=True)])
    else:
        assert "this run changed nothing on the card" in out and "INCOMPLETE" not in out


def test_a_file_that_is_not_there_is_a_plain_failure(monkeypatch, tmp_path, bus, capsys):
    gone = str(tmp_path / "gone.bin")
    assert _cli(monkeypatch, tmp_path, bus, "verify", gone, "0x0") == 1
    assert capsys.readouterr().out == f"error: cannot read {gone}: No such file or directory\nRESULT: FAIL\n"


def test_restore_is_refused_while_litepcie_is_bound(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sf, "SYSFS_PCI", str(_pci(tmp_path, driver="litepcie")))
    monkeypatch.setattr(sf, "LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(sf, "open_bar0", lambda bdf: pytest.fail("BAR0 belongs to litepcie.ko"))
    assert sf.main(["restore", "factory.bin", "--sha256", "0" * 64, "--idcode", "0x03636093", FLAG]) == 1
    assert "error: litepcie.ko is bound" in capsys.readouterr().out


def test_a_slot_that_holds_something_else_is_said_so():
    assert sf.describe_slot(b"\x00" * 5000).startswith("no bitstream, sha256")
