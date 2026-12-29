#!/usr/bin/env python3
"""Collect the latest fpgas-verify result from every fpgas.online Pi at a site, as a markdown table.

Each Pi is read over SSH through the site's jump host, read-only: the boot's report
(/run/fpgas-online/verify.json), the state of fpgas-verify.service, the installed fpgas-online-verify
version, and, when there is no report, the end of the unit's journal. Nothing is loaded, run, stopped or
rebooted, so it is safe while other people use the boards.

That report is what the Pi published as its `fpga-verified` fleet-event, which the site's `/fleet/` pages
and its `verified_serials` gate read; this shows every test in it, not just the overall result.

    uv run --no-project python scripts/collect_verify_status.py --jump USER@JUMPHOST --subnet A.B \\
        --ports 'SWITCH:FIRST-LAST ...' --exclude 'SWITCH:PORT ...' \\
        --known-hosts FILE --host-key-alias ALIAS --ssh-config SSH_CONFIG
    uv run --no-project python scripts/collect_verify_status.py --jump USER@JUMPHOST --subnet A.B \\
        --known-hosts FILE --host-key-alias ALIAS --host ADDRESS --json tmp/verify.json

Every value that belongs to a site is an option, with no default: the jump host (--jump, or
$FPGAS_JUMP_HOST; '' for none), the address prefix of its Pis (--subnet: the Pi on switch s, port p is at
A.B.s.p), the ports to try (--ports) and those not to (--exclude; '' for none), where the Pis' shared host
key is kept (--known-hosts, or $FPGAS_NETBOOT_KNOWN_HOSTS) and the alias it is kept under
(--host-key-alias). The site's own records give them. A run without one stops and names every one that is
missing; --ports and --exclude are not needed with --host.

It tries every port of --ports but those of --exclude, and lists the ports with no Pi on them at the end.
It first checks the jump host, and exits 2 if that cannot be reached; it exits 1 if it read no Pi at all,
if a Pi answered but could not be read, or if an address given with --host did not answer.

Every Pi boots the same netboot root, so they share one host key, which survives root rebuilds (infra
keeps the root's /etc/ssh/ssh_host_* out of the image rsync). It is checked under one alias
(--host-key-alias), in its own known-hosts file (--known-hosts), learned on first use. After a deliberate
rekey, forget it with `ssh-keygen -R ALIAS -f <that file>` (never -H). The jump host's key is checked as
the SSH config says. Run it from a host that can reach the jump host.
"""

import argparse
import collections
import concurrent.futures
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

SSH_TIMEOUT = 60
# The first two parts of an IPv4 address, each 0-255 in ASCII digits with no leading zero (some resolvers
# read 010 as octal 8; \d would take other scripts' digits too).
SUBNET_RE = re.compile(r"(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})")

BOARD_TITLES = {
    "acorn": "Acorn",
    "arty": "Arty A7",
    "netv2": "NeTV2",
    "tt": "TT FPGA",
    "fomu": "Fomu EVT",
    "pcie-other": "Unrecognised PCIe FPGA",
}
# The Acorn module claims every Xilinx or SQRL PCIe endpoint, but only these are Acorns it recognised.
ACORN_KINDS = ("fpgas-online", "sqrl-factory")
REASON_MAX = 140
# What ssh says when the jump host could not forward to the port: there is no Pi there. Anything else (a
# timeout, a refused key) is a Pi, or the jump host, that answered badly.
NO_PI = re.compile(r"channel \d+: open failed|stdio forwarding failed")

# Runs on the Pi under `python3 -`: read-only, stdlib only, prints one JSON object.
REMOTE = r"""
import json, subprocess

def run(*argv):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)

def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None

unit = {}
for line in run("systemctl", "show", "fpgas-verify.service", "-p", "LoadState", "-p", "ActiveState",
                "-p", "SubState", "-p", "Result", "-p", "ExecMainStatus",
                "-p", "ExecMainExitTimestamp")[1].splitlines():
    k, _, v = line.partition("=")
    unit[k] = v
report = read("/run/fpgas-online/verify.json")
journal = None
if report is None:
    journal = run("journalctl", "-b", "-u", "fpgas-verify.service", "--no-pager", "-o", "cat", "-n", "15")[1]
print(json.dumps({
    "hostname": (read("/etc/hostname") or "").strip(),
    "boot_id": (read("/proc/sys/kernel/random/boot_id") or "").strip(),
    "model": (read("/proc/device-tree/model") or "").strip("\0\n"),
    "unit": unit,
    "version": run("dpkg-query", "-W", "-f=${Version}", "fpgas-online-verify")[1].strip() or None,
    "report": report,
    "journal": journal,
}))
"""


# -- which Pis ------------------------------------------------------------------------------------------------


def parse_ports(spec):
    """(switch, port) pairs from a spec: "1:1-3 2:5-6,9" -> [(1, 1), (1, 2), (1, 3), (2, 5), (2, 6), (2, 9)].

    A malformed spec is a ValueError that says what was expected."""
    out = []
    for part in spec.split():
        switch, _, ports = part.partition(":")
        try:
            if not ports:
                raise ValueError
            for item in ports.split(","):
                first, _, last = item.partition("-")
                out += [(int(switch), p) for p in range(int(first), int(last or first) + 1)]
        except ValueError:
            raise ValueError(f"{part!r}: expected SWITCH:PORTS, e.g. 2:1-48 or 1:10,12,14-18") from None
    return out


def address(subnet, switch, port):
    return f"{subnet}.{switch}.{port}"


def name_from_address(ip, subnet):
    """SUBNET.2.47 -> pi-sw2-p47, the name the site gives that port's Pi; anything else as it is."""
    m = re.fullmatch(re.escape(subnet) + r"\.(\d+)\.(\d+)", ip)
    return f"pi-sw{m.group(1)}-p{m.group(2)}" if m else ip


def sort_key(name):
    m = re.fullmatch(r"pi-sw(\d+)-p(\d+)", name)
    return (0, int(m.group(1)), int(m.group(2)), "") if m else (1, 0, 0, name)


# -- reading one Pi -------------------------------------------------------------------------------------------


def _ssh_base(ssh_config, connect_timeout):
    argv = ["ssh"]
    if ssh_config:
        argv += ["-F", str(ssh_config)]
    return [*argv, "-o", "BatchMode=yes", "-o", f"ConnectTimeout={connect_timeout}"]


def ssh_argv(ip, jump, known_hosts, host_key_alias, ssh_config=None, user="root", connect_timeout=10):
    """ssh to one Pi, running REMOTE from stdin. The -o options apply to the Pi only, not the jump host."""
    argv = [
        *_ssh_base(ssh_config, connect_timeout),
        # Every Pi has the netboot root's one host key: checked under one alias, whatever the address.
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", f"HostKeyAlias={host_key_alias}",
        "-o", "CheckHostIP=no",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "HashKnownHosts=no",
        "-o", "ForwardAgent=no",
    ]  # fmt: skip
    if jump:
        argv += ["-J", jump]
    return [*argv, f"{user}@{ip}", "python3", "-"]


def jump_argv(jump, ssh_config=None, connect_timeout=10):
    """A no-op on the jump host, to check it can be reached before trying every port through it."""
    return [*_ssh_base(ssh_config, connect_timeout), "-o", "HashKnownHosts=no", jump, "true"]


def collect_one(ip, options):
    argv = ssh_argv(ip, options.jump, options.known_hosts, options.host_key_alias, options.ssh_config, options.user,
                    options.connect_timeout)  # fmt: skip
    try:
        r = subprocess.run(argv, input=REMOTE, capture_output=True, text=True, timeout=SSH_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return {"address": ip, "error": f"no answer within {SSH_TIMEOUT} s"}
    if r.returncode != 0:
        err = [line for line in (r.stderr or "").splitlines() if line.strip()]
        record = {"address": ip, "error": "; ".join(err[-3:]) or f"ssh exited {r.returncode}"}
        if NO_PI.search(r.stderr or ""):
            record["no_pi"] = True
        return record
    return parse_remote(ip, r.stdout, options.subnet)


# -- making sense of it -------------------------------------------------------------------------------------


def parse_remote(ip, text, subnet):
    """One Pi's status record from what REMOTE printed."""
    try:
        raw = json.loads(text)
    except ValueError:
        return {"address": ip, "error": f"unreadable answer: {text.strip()[:200]!r}"}
    record = {
        "address": ip,
        "host": raw.get("hostname") or name_from_address(ip, subnet),
        "model": raw.get("model", ""),
        "boot_id": raw.get("boot_id", ""),
        "version": raw.get("version"),
        "unit": raw.get("unit", {}),
    }
    try:
        report = None if raw.get("report") is None else json.loads(raw["report"])
    except ValueError:
        return {**record, "error": "/run/fpgas-online/verify.json is not JSON"}
    return {**record, **summarize(report, record["unit"], raw.get("journal")), "report": report}


def summarize(report, unit, journal=None):
    """{"status", "reason", "checked_at", "boards"} from a verify.json report and the unit's state.

    Without a report: "verifying" while the unit runs, "not installed" with no unit, else "no report".
    """
    if report is None:
        if unit.get("LoadState") == "not-found":
            return {"status": "not installed", "reason": "no fpgas-verify.service", "boards": []}
        if unit.get("ActiveState") == "activating":
            return {"status": "verifying", "reason": "fpgas-verify is running", "boards": []}
        lines = [line for line in (journal or "").splitlines() if line.strip()]
        why = lines[-1] if lines else f"unit {unit.get('ActiveState', '?')}/{unit.get('Result', '?')}"
        return {"status": "no report", "reason": why, "boards": []}
    boards = []
    for b in report.get("boards", []):
        name = b.get("board", "?")
        if name == "acorn" and b.get("kind", (b.get("found") or {}).get("kind")) not in ACORN_KINDS:
            name = "pcie-other"
        boards.append({
            "board": name,
            "variant": b.get("variant") or "-",
            "result": b.get("result", "?"),
            "tests": [(t.get("test", "?"), t.get("result", "?")) for t in b.get("tests", [])],
            "reason": b.get("reason", ""),
        })  # fmt: skip
    out = {"status": report.get("result", "?"), "reason": report.get("reason", ""),
           "checked_at": report.get("checked_at"), "boards": boards}  # fmt: skip
    if unit.get("ActiveState") == "activating":
        out["note"] = "a new check is running; this is the previous report"
    return out


def board_title(name):
    return BOARD_TITLES.get(name, name)


def model_short(model):
    """A short name for a Pi model: "Raspberry Pi 3 Model B Plus Rev 1.3" -> "Pi 3B+",
    "Xunlong Orange Pi PC" -> "Orange Pi PC"."""
    m = re.match(r"Raspberry Pi (Compute Module )?(\d+)(?: Model ([AB])( Plus)?)?", model or "")
    if m:
        return ("CM" if m.group(1) else "Pi ") + m.group(2) + (m.group(3) or "") + ("+" if m.group(4) else "")
    return re.sub(r"^Xunlong ", "", model or "") or "-"


def short(text, limit=REASON_MAX):
    text = re.sub(r"\s+", " ", text or "").strip().replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def tests_cell(tests):
    cells = [f"{name}={'**' + result + '**' if result != 'pass' else result}" for name, result in tests]
    return " ".join(cells) or "-"


def rows(records):
    """One table row per board found, or one per Pi that found none."""
    out = []
    for r in records:
        checked = (r.get("checked_at") or "-").replace("+00:00", "Z")
        if not r["boards"]:
            out.append([r["host"], model_short(r.get("model")), "-", "-", r["status"], "-", short(r.get("reason")),
                        checked, r.get("version") or "-"])  # fmt: skip
        for b in r["boards"]:
            reason = b["reason"] or (r.get("reason") if len(r["boards"]) == 1 else "")
            out.append([r["host"], model_short(r.get("model")), board_title(b["board"]), b["variant"], b["result"],
                        tests_cell(b["tests"]), short(reason), checked, r.get("version") or "-"])  # fmt: skip
    return out


def by_board(records):
    """{board title: {"pis": n, "results": Counter, "tests": {test: Counter}}}."""
    out = {}
    for r in records:
        for b in r["boards"]:
            entry = out.setdefault(board_title(b["board"]), {"pis": 0, "results": collections.Counter(), "tests": {}})
            entry["pis"] += 1
            entry["results"][b["result"]] += 1
            for test, result in b["tests"]:
                entry["tests"].setdefault(test, collections.Counter())[result] += 1
    return out


def markdown(records, unreachable, collected_at, subnet):
    found = [r for r in records if "error" not in r]
    lines = [f"Collected {collected_at} from {len(found)} Pis by `scripts/collect_verify_status.py`.", ""]
    lines += ["| Board | Pis | Result | Tests (passed / run) |", "|---|---|---|---|"]
    for title, entry in sorted(by_board(found).items()):
        results = ", ".join(f"{k} {v}" for k, v in sorted(entry["results"].items()))
        tests = ", ".join(f"{t} {c['pass']}/{sum(c.values())}" for t, c in entry["tests"].items())
        lines.append(f"| {title} | {entry['pis']} | {results} | {tests or '-'} |")
    no_board = collections.Counter(r["status"] for r in found if not r["boards"])
    if no_board:
        lines.append(f"| (no board) | {sum(no_board.values())} | "
                     + ", ".join(f"{k} {v}" for k, v in sorted(no_board.items())) + " | - |")  # fmt: skip
    lines += ["", "| Host | Pi | Board | Variant | Result | Tests | Reason | Checked (UTC) | fpgas-online-verify |",
              "|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    lines += ["| " + " | ".join(row) + " |" for row in rows(found)]
    failed = [r for r in records if "error" in r]
    if failed:
        lines += ["", "Could not be read: " + ", ".join(f"{r['address']} ({short(r['error'], 60)})" for r in failed)]
    if unreachable:
        lines += ["", f"No Pi answered on {len(unreachable)} ports: {compact(unreachable, subnet)}."]
    return "\n".join(lines) + "\n"


def compact(addresses, subnet):
    """SUBNET.1.1, SUBNET.1.2, SUBNET.1.3 and SUBNET.2.5 -> "sw1 p1-3; sw2 p5"; any other address as it is."""
    ports = collections.defaultdict(list)
    other = []
    for ip in addresses:
        m = re.fullmatch(re.escape(subnet) + r"\.(\d+)\.(\d+)", ip)
        if m:
            ports[int(m.group(1))].append(int(m.group(2)))
        else:
            other.append(ip)
    parts = []
    for switch in sorted(ports):
        runs, nums = [], sorted(ports[switch])
        start = prev = nums[0]
        for n in [*nums[1:], None]:
            if n is not None and n == prev + 1:
                prev = n
                continue
            runs.append(f"p{start}" if start == prev else f"p{start}-{prev}")
            if n is not None:
                start = prev = n
        parts.append(f"sw{switch} " + ",".join(runs))
    return "; ".join(parts + other)


def is_unreachable(record):
    """No Pi there at all (the jump host could not forward to it), as opposed to a Pi that answered badly."""
    return bool(record.get("no_pi"))


# -- the command ---------------------------------------------------------------------------------------------


# The options that belong to a site: (option, its environment variable or None, needed with --host). Only --jump
# and --exclude may be '' (none); an empty value of any other is as good as none given.
MAY_BE_EMPTY = ("--jump", "--exclude")
SITE_OPTIONS = (
    ("--jump", "FPGAS_JUMP_HOST", True),
    ("--subnet", None, True),
    ("--ports", None, False),
    ("--exclude", None, False),
    ("--known-hosts", "FPGAS_NETBOOT_KNOWN_HOSTS", True),
    ("--host-key-alias", None, True),
)


def build_parser():
    """The command's options. A site's values have no default here: only their environment variable, if any."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--jump",
        default=os.environ.get("FPGAS_JUMP_HOST"),
        help="the site's jump host, USER@HOST ('' for none; default $FPGAS_JUMP_HOST)",
    )
    parser.add_argument(
        "--subnet",
        help="the first two parts of the site's Pi addresses, A.B: the Pi on switch s, port p is at A.B.s.p",
    )
    parser.add_argument(
        "--ssh-config",
        type=pathlib.Path,
        default=os.environ.get("FPGAS_SSH_CONFIG"),
        help="an ssh_config for the jump host and identity, e.g. fpgas.online-infra's "
        "ansible/ssh.cfg (default $FPGAS_SSH_CONFIG, else your own)",
    )
    parser.add_argument(
        "--known-hosts",
        default=os.environ.get("FPGAS_NETBOOT_KNOWN_HOSTS"),
        help="where the netboot Pis' shared host key is kept (default $FPGAS_NETBOOT_KNOWN_HOSTS)",
    )
    parser.add_argument("--host-key-alias", help="the name that shared host key is kept under in --known-hosts")
    parser.add_argument("--user", default="root", help="the login on the Pis (default root)")
    parser.add_argument("--ports", help="SWITCH:PORTS ... to try, e.g. 2:1-48 or 1:10,12,14-18")
    parser.add_argument("--exclude", help="SWITCH:PORTS ... not to try ('' for none)")
    parser.add_argument("--host", action="append", help="read only this address (repeatable); overrides --ports")
    parser.add_argument("--connect-timeout", type=int, default=10, help="seconds for each SSH connection")
    parser.add_argument("--parallel", type=int, default=8, help="Pis read at once (default 8)")
    parser.add_argument("--json", type=pathlib.Path, help="also write every record, with the full reports, here")
    return parser


def missing_site_options(options):
    """Each site option not given (and not in its environment variable), or given empty where it may not be, as the
    user would write it."""
    out = []
    for option, env, with_host in SITE_OPTIONS:
        if options.host and not with_host:
            continue
        value = getattr(options, option[2:].replace("-", "_"))
        if value is None or (value == "" and option not in MAY_BE_EMPTY):
            out.append(f"{option} (or ${env})" if env else option)
    return out


def subnet_ok(subnet):
    m = SUBNET_RE.fullmatch(subnet)
    return bool(m) and all(int(part) <= 255 for part in m.groups())


def main(argv=None):
    parser = build_parser()
    options = parser.parse_args(argv)
    missing = missing_site_options(options)
    if missing:
        parser.error("these belong to the site and have no default; give " + ", ".join(missing))
    if not subnet_ok(options.subnet):
        parser.error(
            f"--subnet {options.subnet!r}: expected the first two parts of an address, A.B, "
            "each 0-255 with no leading zero"
        )
    try:  # checked whenever given, though --host overrides them
        excluded = set(parse_ports(options.exclude or ""))
        ports = [sp for sp in parse_ports(options.ports or "") if sp not in excluded]
    except ValueError as e:
        parser.error(str(e))
    options.known_hosts = os.path.expanduser(options.known_hosts)
    pathlib.Path(options.known_hosts).parent.mkdir(parents=True, exist_ok=True)

    if options.jump:
        try:
            r = subprocess.run(jump_argv(options.jump, options.ssh_config, options.connect_timeout),
                               capture_output=True, text=True, timeout=SSH_TIMEOUT, check=False)  # fmt: skip
            why = (r.stderr or "").strip() or f"ssh exited {r.returncode}"
        except subprocess.TimeoutExpired:
            r, why = None, f"no answer within {SSH_TIMEOUT} s"
        if r is None or r.returncode != 0:
            print(f"collect_verify_status: cannot reach the jump host {options.jump}: {why}", file=sys.stderr)
            return 2

    addresses = options.host or [address(options.subnet, s, p) for s, p in ports]
    collected_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    with concurrent.futures.ThreadPoolExecutor(max_workers=options.parallel) as pool:
        records = list(pool.map(lambda ip: collect_one(ip, options), addresses))
    unreachable = [r["address"] for r in records if is_unreachable(r)]
    records = [r for r in records if not is_unreachable(r)]
    records.sort(key=lambda r: sort_key(r.get("host") or name_from_address(r["address"], options.subnet)))
    sys.stdout.write(markdown(records, unreachable, collected_at, options.subnet))
    if options.json:
        options.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {"collected_at": collected_at, "pis": records, "unreachable": unreachable}
        options.json.write_text(json.dumps(payload, indent=2) + "\n")
    read = [r for r in records if "error" not in r]
    if not read:
        print("collect_verify_status: no Pi could be read", file=sys.stderr)
        return 1
    if options.host and unreachable:
        print(f"collect_verify_status: no Pi at {', '.join(unreachable)}", file=sys.stderr)
        return 1
    return 1 if len(read) < len(records) else 0


if __name__ == "__main__":
    sys.exit(main())
