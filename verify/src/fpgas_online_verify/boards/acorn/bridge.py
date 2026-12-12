"""Bind the PCIe host bridge again when the kernel gave it up at boot with a card behind it (#328).

At a cold start an Acorn can train its link and still not answer the kernel's first configuration read. The
brcm-pcie driver then finds an empty bus and removes the whole host bridge. The card is configured and running,
but there is no bus left to rescan, so it stays invisible until the next boot. Seen twice on acorn-linden's host,
on 14 October and 26 November 2026; both times binding the driver again brought the card back.

The kernel log tells this from an empty slot, whose bridge has no driver either: there the last thing brcm-pcie
said is "link down", and nothing is done. With no link line (the log is a ring, and the boot's lines are gone
after some days) the bind is tried: with no card it finds nothing and changes nothing.

Tried once per check, never in a loop, and always said in the report: a card that needed it did not come up as it
should. Only on a Raspberry Pi 5, where it was measured. A Compute Blade's bridge is left alone: there a re-bind
did not bring a lost card back, and the blade then restarted for two hours (#213).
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


def last_link(name, run=run):
    """The last the kernel log says: "up" or "down", of this bridge's link; None when it says nothing."""
    try:
        _, log = run(["dmesg"], 10)
    except Problem:
        return None
    said = re.findall(LINK_RE.format(re.escape(name)), log)
    return said[-1] if said else None


def write_bind(path, name):
    path.write_text(name)


def recover(model, run=run, root=PLATFORM, bind=write_bind):
    """Bind each dropped bridge again, once; a sentence for each one tried."""
    if not model.startswith(MODEL):
        return []
    out = []
    for name in unbound(root):
        link = last_link(name, run)
        if link == "down":
            continue
        why = "although its link was up" if link == "up" else "and the kernel log no longer says why"
        try:
            bind(root / "drivers" / DRIVER / "bind", name)
        except OSError as e:
            got = f"binding it again failed: {e.strerror or e}"
        else:
            bound = (root / "devices" / name / "driver").exists()
            got = "the check bound it again" if bound else "the check tried to bind it again and it still has no driver"
        out.append(f"PCIe host bridge {name} had no driver when the check began, {why}; {got} (#328)")
    return out
