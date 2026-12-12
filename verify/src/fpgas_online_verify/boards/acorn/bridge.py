"""Bind the PCIe host bridge again when the kernel gave it up at boot with a card behind it (#328).

At a cold start an Acorn can train its link and still not answer the kernel's first configuration read. The
brcm-pcie driver then finds an empty bus and removes the whole host bridge. The card is configured and running,
but there is no bus left to rescan, so it stays invisible until the next boot. Seen twice on acorn-linden's host,
on 14 October and 26 November 2026; both times binding the driver again brought the card back.

It binds only on the kernel log's word that the link came up. An empty slot's bridge has no driver either: there the
log says "link down", and nothing is done or said. With no link line (the log is a ring, and the boot's lines are
gone after some days) or no readable log, nothing is bound and the report says so. The boot check always has the line.

Tried once per check, never in a loop, and always said in the report: a card that needed it did not come up as it
should. Only on a Raspberry Pi 5, where it was measured. A Compute Module's bridge is left alone, a CM5's too (so not
core.is_pi5): on a Compute Blade a re-probe did not bring a lost card back, and it restarted for two hours (#213).
"""

import pathlib
import re

from ...core import Problem, run

MODEL = "Raspberry Pi 5"
PLATFORM = pathlib.Path("/sys/bus/platform")
DRIVER = "brcm-pcie"
LINK_RE = r"brcm-pcie {}: link (up|down)"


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


def rebind(name, root, bind):
    """Bind the bridge again, once; what came of it."""
    driver = root / "devices" / name / "driver"
    try:
        bind(root / "drivers" / DRIVER / "bind", name)
    except OSError as e:
        if driver.exists():  # another check, or a person, was first
            return "something else bound it again while the check ran"
        return f"binding it again failed: {e.strerror or e}"
    return (
        "the check bound it again" if driver.exists() else "the check tried to bind it again and it still has no driver"
    )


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
            got = rebind(name, root, bind)
            out.append(
                f"PCIe host bridge {name} had no driver when the check began, although its link was up; {got} (#328)"
            )
        elif not links:
            why = f"cannot be read ({unread})" if unread else "no longer says why"
            out.append(f"PCIe host bridge {name} has no driver and the kernel log {why}, so it was left alone; "
                       "restart the Pi to look for a card there (#328)")  # fmt: skip
    return out
