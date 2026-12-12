"""Unit tests for designs/_host/bios_console.py: attaching to a LiteX BIOS and running commands on it."""

import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "designs" / "_host"))

import bios_console

from .bios_fakes import PROMPT, FakeBios, lines

IDENT = "fpgas-online DDR Test SoC -- NeTV2 2026-10-01 11:00:01"
REPLIES = {"ident": lines("Ident: " + IDENT), "mem_list": lines("Available memory regions:", "ROM  0x0 0x20000 ")}


def console(fake):
    return bios_console.BiosConsole(fake, clock=fake.clock)


def test_strip_ansi_takes_the_colour_out_of_the_prompt():
    assert bios_console.strip_ansi(PROMPT.decode()) == "litex> "


def test_attach_finds_the_coloured_prompt():
    fake = FakeBios(REPLIES)
    console(fake).attach()
    assert fake.commands == ["", ""]  # the second newline confirms the prompt answers


def test_attach_discards_boot_output_that_was_waiting_in_the_port():
    # An FTDI UART (the Arty's) hands over the finished boot log when the port is opened.
    fake = FakeBios(REPLIES, stale=lines("Memtest at 0x40000000 (2.0MiB)...", "Memtest OK") + PROMPT)
    bios = console(fake)
    bios.attach()
    assert "Memtest OK" in bios.stale
    assert bios.command("ident") == ["Ident: " + IDENT]


def test_attach_waits_for_a_bios_that_is_still_booting():
    fake = FakeBios(REPLIES, deaf_newlines=3)
    console(fake).attach(timeout=30)
    assert fake.commands == ["", ""]


def test_attach_gives_up_when_nothing_answers():
    fake = FakeBios(silent=True)
    with pytest.raises(bios_console.NoPrompt) as e:
        console(fake).attach(timeout=10)
    assert "no BIOS prompt" in str(e.value)
    assert 10 <= fake.now < 15


def test_attach_does_not_take_an_echo_for_a_prompt():
    # A design that only echoes (the iCE40 UART firmware, a loopback plug) is not a BIOS.
    class Echo(FakeBios):
        def write(self, data):
            self.rx += data
            return len(data)

    fake = Echo()
    with pytest.raises(bios_console.NoPrompt):
        console(fake).attach(timeout=5)


def test_old_output_that_arrives_after_the_drain_is_not_taken_for_an_answer():
    # An echo-only design behind the TT FPGA's bridge: what it printed at start, ending with a prompt, is
    # handed over only after the port is open, so it arrives with the echo of the first newline.
    class LateEcho(FakeBios):
        held = lines("LiteX custom firmware", "fpgas-online UART Test SoC -- TT FPGA") + b"litex> "

        def write(self, data):
            self.rx += self.held + bytes(data)
            self.held = b""
            return len(data)

    fake = LateEcho()
    with pytest.raises(bios_console.NoPrompt):
        console(fake).attach(timeout=10)


def test_attach_ends_with_nothing_left_in_the_port():
    fake = FakeBios(REPLIES, deaf_newlines=1)
    console(fake).attach(timeout=30)
    assert fake.rx == b""
    assert fake.commands == ["", ""]


def test_command_returns_the_reply_without_echo_or_prompt():
    fake = FakeBios(REPLIES)
    bios = console(fake)
    bios.attach()
    assert bios.command("mem_list") == ["Available memory regions:", "ROM  0x0 0x20000"]


def test_a_reply_that_is_already_there_costs_no_read_timeout():
    # A read for more bytes than have arrived sits out its timeout: a command whose reply is waiting
    # must not ask for more than is there.
    fake = FakeBios(REPLIES)
    bios = console(fake)
    bios.attach()
    before = fake.now
    bios.command("mem_list")
    assert fake.now == before


def test_command_keeps_the_last_state_of_a_progress_line():
    # memtest rewrites its progress line with bare carriage returns.
    progress = b"  Write: 0x40000000-0x40000000 0B   \r  Write: 0x40000000-0x40200000 2.0MiB   \r" + lines("")
    fake = FakeBios({"sdram_test": lines("Memtest at 0x40000000 (2.0MiB)...") + progress + lines("Memtest OK")})
    bios = console(fake)
    bios.attach()
    assert bios.command("sdram_test") == [
        "Memtest at 0x40000000 (2.0MiB)...",
        "Write: 0x40000000-0x40200000 2.0MiB",
        "Memtest OK",
    ]


def test_command_that_never_returns_to_the_prompt_times_out_with_what_it_printed():
    fake = FakeBios()
    bios = console(fake)
    bios.attach()
    fake.replies["sdram_init"] = lines("Initializing SDRAM @0x40000000...")
    fake_write = fake.write

    def write_without_prompt(data):
        n = fake_write(data)
        del fake.rx[-len(PROMPT) :]
        return n

    fake.write = write_without_prompt
    with pytest.raises(bios_console.NoPrompt) as e:
        bios.command("sdram_init", timeout=5)
    assert "sdram_init" in str(e.value)
    assert "Initializing SDRAM" in e.value.output


def test_ident_reads_the_identifier():
    fake = FakeBios(REPLIES)
    bios = console(fake)
    bios.attach()
    assert bios.ident() == IDENT


def test_ident_is_none_when_the_command_is_unknown():
    fake = FakeBios()
    bios = console(fake)
    bios.attach()
    assert bios.ident() is None


def test_result_json_is_one_parseable_line(capsys):
    bios_console.print_result_json({"test": "ddr", "result": "pass", "errors": 0})
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    marker, _, payload = out[0].partition(" ")
    assert marker == "RESULT_JSON"
    assert json.loads(payload) == {"test": "ddr", "result": "pass", "errors": 0}


def test_echo_gives_the_bytes_that_did_not_come_back_as_themselves():
    class Flip(FakeBios):
        def write(self, data):
            n = FakeBios.write(self, data)
            if bytes(data) == b"b":
                self.rx[-1:] = b"B"
            if bytes(data) == b"c":
                del self.rx[-1:]
            return n

    fake = Flip(REPLIES)
    bios = console(fake)
    bios.attach()
    assert bios.echo(b"abcd") == [(ord("b"), ord("B")), (ord("c"), None)]


def test_the_prompt_is_over_only_with_the_space_that_ends_it():
    # "litex> " ends with a space, which can arrive after the read that brought the ">". Left in the port,
    # it would be read as the echo of the next byte typed (seen on a NeTV2: every echo one byte late).
    fake = FakeBios(REPLIES, chunk=1)
    bios = console(fake)
    bios.attach()
    bios.command("mem_list")
    assert fake.rx == b""
    assert bios.echo(b"ab") == []


def test_a_prompt_that_arrives_a_byte_at_a_time_is_still_found():
    # A read can end inside the prompt's colour codes; the reply must come out the same.
    fake = FakeBios(REPLIES, chunk=1)
    bios = console(fake)
    bios.attach()
    assert bios.command("mem_list") == ["Available memory regions:", "ROM  0x0 0x20000"]
    assert bios.ident() == IDENT


def test_a_port_that_never_goes_quiet_is_not_drained_for_ever():
    class Noisy(FakeBios):
        def read(self, size=1):
            self.now += 0.01
            return b"\x00"

    fake = Noisy(silent=True)
    with pytest.raises(bios_console.NoPrompt):
        console(fake).attach(timeout=10)
    assert fake.now < 30
