"""Which graphics cards this PC has, straight from Windows (DXGI), and which one does the heavy work."""
import ctypes
import logging
import os
import re
import sys
import uuid
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache

log = logging.getLogger("graphics")

BRANDS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel"}
# Inside a processor. "Intel Arc A770" and "Radeon RX 7600" are cards of their own.
_INTEGRATED = re.compile(r"Radeon(\(TM\))?( RX)?( Vega \d+)? Graphics|Radeon(\(TM\))? \d{3}M|Intel(?!.*Arc.* [AB]\d{3})|llvmpipe|Basic Render", re.I)
_SOFTWARE = 2  # Windows' own stand-in for a card
_NOT_FOUND = 0x887A0002
_PREFERENCES = r"Software\Microsoft\DirectX\UserGpuPreferences"


@dataclass(frozen=True)
class Card:
    number: int  # as DirectX counts them
    name: str
    brand: str
    memory: int  # its own, in bytes; built-in ones have little


class _Description(ctypes.Structure):  # DXGI_ADAPTER_DESC1
    _fields_ = [("name", wintypes.WCHAR * 128), ("vendor", wintypes.UINT), ("device", wintypes.UINT), ("system", wintypes.UINT),
                ("revision", wintypes.UINT), ("memory", ctypes.c_size_t), ("kept", ctypes.c_size_t), ("shared", ctypes.c_size_t),
                ("luid", ctypes.c_longlong), ("flags", wintypes.UINT)]


def _call(thing, place: int, *args, types=()) -> int:
    """A function of a COM object, by its place in the table."""
    table = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[place])(thing, *args) & 0xFFFFFFFF


def _find() -> list[Card]:
    factory, found = ctypes.c_void_p(), []
    wanted = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)  # IDXGIFactory1
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(wanted), ctypes.byref(factory)):
        raise OSError("DXGI doesn't answer")
    try:
        for number in range(32):
            adapter, about = ctypes.c_void_p(), _Description()
            result = _call(factory, 12, number, ctypes.byref(adapter), types=(wintypes.UINT, ctypes.c_void_p))  # EnumAdapters1
            if result == _NOT_FOUND or not adapter:
                break
            try:
                if not _call(adapter, 10, ctypes.byref(about), types=(ctypes.c_void_p,)) and not about.flags & _SOFTWARE:  # GetDesc1
                    found.append(Card(number, about.name.strip(), BRANDS.get(about.vendor, ""), about.memory))
            finally:
                _call(adapter, 2)  # Release
    finally:
        _call(factory, 2)
    return found


@cache
def cards() -> tuple[Card, ...]:
    try:
        found = tuple(_find())
    except (OSError, AttributeError, ValueError):
        log.exception("Could not ask Windows for the graphics cards")
        found = ()
    log.info("Graphics cards: %s", ", ".join(f"{card.name} ({card.memory / 1024 ** 3:.1f} GB)" for card in found) or "unknown")
    return found


def built_in(name: str) -> bool:
    return bool(_INTEGRATED.search(name))


def best() -> Card | None:
    """A separate one with the most memory. Many PCs have a slow one inside the processor as well, which can borrow a lot."""
    return max(cards(), key=lambda card: (not built_in(card.name), card.memory, -card.number), default=None)


def prefer_fast_card(program: str = "") -> None:
    """Tells Windows to draw this program with the fast card, for PCs with two. Whoever has chosen something else keeps it.
    Counts from the next start; the installer does the same before the first one."""
    if not program and not getattr(sys, "frozen", False):
        return
    program = program or os.path.abspath(sys.executable)
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _PREFERENCES) as key:
            try:
                winreg.QueryValueEx(key, program)
            except FileNotFoundError:
                winreg.SetValueEx(key, program, 0, winreg.REG_SZ, "GpuPreference=2;")
    except OSError:
        log.exception("Could not ask for the fast graphics card")
