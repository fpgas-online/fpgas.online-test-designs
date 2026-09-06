"""Compatibility shim: ``UARTTxIdentifier`` now lives in ``designs._shared``.

The board scripts in this directory import it as ``from pmod_pin_id import
UARTTxIdentifier``; keep that working while sharing the module with other
pin-identification designs (e.g. ``hdmi-loopback``).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from designs._shared.uart_tx_identifier import UARTTxIdentifier

__all__ = ["UARTTxIdentifier"]
