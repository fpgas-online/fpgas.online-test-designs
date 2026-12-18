"""Bind the PCIe host bridge again when the kernel gave it up at boot with a card behind it (#328).

At a cold start an Acorn can train its link and still not answer the kernel's first configuration read. The
brcm-pcie driver then finds an empty bus and removes the whole host bridge. The card is configured and running,
but there is no bus left to rescan, so it stays invisible until the next boot. Seen twice on acorn-linden's host,
on 14 October and 26 November 2026; both times binding the driver again brought the card back.

It binds only on the kernel log's word that the link came up. An empty slot's bridge has no driver either: there the
log says "link down", and nothing is done or said. With no link line (the log is a ring, and the boot's lines are
gone after some days) or no readable log, nothing is bound and the report says so. The boot check always has the line.

Tried once per check, never in a loop, and always said in the report: a card that needed it did not come up as it
should. The report also quotes what the kernel's probe after the bind said about the link. "link down" means the
card was not presenting PCIe then (the FPGA not configured, or its design not running). "link up" with the card still
not found means it trained a link but did not answer the kernel. On 18 December 2026 a bind on acorn-linden's host did
not bring the card back, and its log was not kept, so that case could not be told apart.

Only on a Raspberry Pi 5, where it was measured. A Compute Module's bridge is left alone, a CM5's too (so not
core.is_pi5): on a Compute Blade a re-probe did not bring a lost card back, and it restarted for two hours (#213).
"""

import pathlib
import re

from ...core import Problem, run

MODEL = "Raspberry Pi 5"
PLATFORM = pathlib.Path("/sys/bus/platform")
DRIVER = "brcm-pcie"
LINK_RE = r"brcm-pcie {}: link (up|down)"
LINE_RE = r"brcm-pcie {}: (link (?:up|down)[^\n]*)"
SAID_MAX = 60  # of the probe's line quoted, so a sentence stays within an event value (300, checks.fit)


def unbound(root=PLATFORM):
    """The names of the PCIe host bridges no driver has."""
    return sorted(d.name for d in (root / "devices").glob("*.pcie") if not (d / "driver").exists())


def kernel_log(run=run):
    """The kernel log's text. A log that cannot be read is a Problem, never an empty one."""
    rc, log = run(["dmesg"], 10, errors="replace")
    if rc != 0:
        raise Problem("error", f"dmesg exited {rc}: {log.strip()}")
    return log


def write_bind(path, name):
    path.write_text(name)


def probe_said(name, before, run):
    """What the kernel said about the bridge's link since `before` (the log read before the bind): the probe's
    own line, or why there is none."""
    try:
        after = kernel_log(run)
    except Problem as p:
        return f"the kernel log after it cannot be read ({p.reason[:SAID_MAX]})"
    pattern = LINE_RE.format(re.escape(name))
    new = re.findall(pattern, after)[len(re.findall(pattern, before)) :]
    if not new:
        return "the kernel logged no link line for it after the bind"
    return f'the kernel\'s probe after it said "{new[-1].strip()[:SAID_MAX]}"'


def rebind(name, root, bind, run, log):
    """Bind the bridge again, once; what came of it, with what the kernel's probe then said about the link."""
    driver = root / "devices" / name / "driver"
    try:
        bind(root / "drivers" / DRIVER / "bind", name)
    except OSError as e:
        if driver.exists():  # another check, or a person, was first
            return "something else bound it again while the check ran"
        return f"binding it again failed: {e.strerror or e}"
    if driver.exists():
        got = "the check bound it again"
    else:
        got = "the check tried to bind it again and it still has no driver"
    return f"{got}; {probe_said(name, log, run)}"


def recover(model, run=run, root=PLATFORM, bind=write_bind):
    """Bind each bridge the kernel dropped after its link came up; a sentence for each bridge that was bound, or
    that has no driver for a reason the kernel log does not give."""
    names = unbound(root) if model.startswith(MODEL) else []
    if not names:
        return []
    try:
        log, unread = kernel_log(run), None
    except Problem as p:
        log, unread = "", p.reason[:120]  # a sentence fits an event value (checks.fit)
    out = []
    for name in names:
        links = re.findall(LINK_RE.format(re.escape(name)), log)
        if links and links[-1] == "up":
            got = rebind(name, root, bind, run, log)
            out.append(
                f"PCIe host bridge {name} had no driver when the check began, although its link was up; {got} (#328)"
            )
        elif not links:
            why = f"cannot be read ({unread})" if unread else "no longer says why"
            out.append(f"PCIe host bridge {name} has no driver and the kernel log {why}, so it was left alone; "
                       "restart the Pi to look for a card there (#328)")  # fmt: skip
    return out
