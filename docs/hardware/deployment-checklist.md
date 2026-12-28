# New Device Deployment Checklist

When deploying a new device of an **existing type** (e.g. adding another Arty A7 or LiteFury to a site), the following files need to be updated.

This checklist does NOT cover adding a new device type — that requires new gateware, CI jobs, test scripts, and documentation.

## Files to Update

### 1. Site dnsmasq configuration (on the gateway server)

**PS1 (val2)** — `/etc/dnsmasq.d/pibs.conf`: add a `dhcp-host` entry for the new RPi's MAC address with hostname, IP, and a comment describing the board type.

**Welland (tweed)** — nothing to add for the network: every switch port is its own VLAN and the Pi plugged into switch `s` port `p` becomes `pi-sw<s>-p<p>` at `10.21.s.p` automatically. Instead:
- Plug the board in. The site's [network topology](site-welland.md#network-topology) gives the switches and how a port sets a Pi's name and address; which board is on which port is not fixed: each Pi's boot check reports the board it carries. For a Tiny Tapeout board the software does not depend on the port: fpgas.online-infra's catalogue says "plug it in anywhere" and "Never add a switch or a port here" (`ansible/inventory/host_vars/fpgas.online.yml`, at infra bccf837).
- For a Tiny Tapeout board, a row in the `tt_boards` catalogue in fpgas.online-infra `ansible/inventory/host_vars/fpgas.online.yml` is optional: there, "A board that is in no row is shown all the same", and a row only gives the board a page address, a title and a description. To give it one, add `usb_serial: "<serial>"` (quoted) to its row, as that file's comment says. Then deploy the web tier:
  - `ansible/web.yml --tags ttsite`, the command this step gave, does nothing: "The playbooks carry no tags, so a run with `--tags` runs none of the roles." (fpgas.online-infra `docs/gateway/deploy.md`, section 3, at infra bccf837).
  - That page, and infra's `README.md`, give the web tier deploy as `uv run ansible-playbook ansible/web.yml --limit fpgas.online`.
  - Its `ttsite` role renders `/etc/fpgas-online/tt-boards.yaml` on the web server and loads it into the site (`manage.py ttsite_loadboards`), from `ansible/roles/ttsite/tasks/boards.yml`. The Pi NFS root gets no catalogue: "No catalogue goes into the root", and infra's `ansible/roles/fixpi/tasks/tt-site.yml` removes the file from the root, since the Pi's bridge learns what its board is from the board.
- The welland.fpgas.online board list needs no fixture. It comes from fleet self-registration, each Pi's own report: infra's comment on it says "The /fpgas/ board list comes from it alone" (`ansible/inventory/host_vars/fpgas.online.yml`), and infra's `ansible/roles/site/tasks/django.yml` seeds no board data ("site PR #47 deleted the pibfpgas fixtures and their table"). What fpgas.online-site does with the report is in that repository, not read for this page.

### 2. Site documentation

**File**: `docs/hardware/site-welland.md` or `docs/hardware/site-ps1.md`

- Add the new host to its board type's section (Arty, NeTV2, Fomu, TT FPGA, Acorn/LiteFury, etc.): to its table where the section has one (the Arty and Fomu sections of `site-welland.md` are prose)
- Include what the section's table has columns for (for example the Pi's MAC and revision code, and the FPGA's serial or DNA). Status is not kept there: whether a board passes is in the [current verify results](../verify/current-results.md#current-results)

### 3. Hardware README deployment counts

**File**: `docs/hardware/README.md`

- Update the deployed/pending counts in the FPGA Boards table for the appropriate board type and site
- If a pending device is being deployed, decrement the pending count and increment the deployed count

### 4. Device-specific documentation

**File**: The board's own doc file (e.g. `acorn.md`, `fomu-evt.md`, etc.)

- The board pages hold no host inventory: which host carries which board is in the site's record
  (`site-welland.md`, `site-ps1.md`, step 2). Update that, not the board's page.

### 5. Test infrastructure configuration

**File**: `verify_hardware.py`

- Add the new host to the `HOSTS` dict with the correct board type, gateway, target IP, and any variant info
- If the board type has a specific programming command, ensure `PROGRAM_CMD` or `HOST_PROGRAM_CMD` covers it

### 6. PoE switch configuration (physical)

On the PoE switch:
- Enable PoE on the new port if not already enabled
- Verify the RPi PXE boots and gets an IP from dnsmasq

## Verification Steps

After updating all files:

1. **PXE boot**: Verify the RPi boots via PXE/NFS from the gateway
2. **SSH access**: Confirm `ssh root@<gateway> 'ssh root@<new-host> hostname'` works. That form cannot work through the gateway's jump account, which "only provides the TCP forward" ([verify-hardware.md](../verify-hardware.md)). Use the form `_build_ssh_cmd` in `verify_hardware.py` builds, a jump through the gateway to the host: `ssh -o ProxyJump=<user>@<gateway> <user>@<host address> hostname`, where the host's user is `root` unless the host's entry names another (`host_user`)
3. **FPGA detection**: Confirm the FPGA is detected (lsusb for USB devices, lspci for PCIe)
4. **Programming**: Run `openFPGALoader` (or appropriate tool) to program a test bitstream
5. **Test**: Run `verify_hardware.py --host <new-host>` to execute the full test suite
6. **Commit**: Commit all documentation changes with a message like "Add pi-sw<s>-p<p> Arty A7 to Welland site"

## Example: Adding an Arty A7 at PS1

```
1. On val2: Add dhcp-host line to /etc/dnsmasq.d/pibs.conf
2. Edit docs/hardware/site-ps1.md: Add row to Arty A7 Hosts table
3. Edit docs/hardware/README.md: Increment PS1 (deployed) count for Arty A7
4. Edit verify_hardware.py: Add "ps1-piNN" to HOSTS dict
5. Power on the RPi, verify PXE boot, run verify_hardware.py
6. Commit and push
```
