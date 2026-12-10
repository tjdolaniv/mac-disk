"""Optional Darwin private-allocation metadata. Never read file contents."""
import ctypes
import os
import struct
import sys


class AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_uint16), ("reserved", ctypes.c_uint16),
                ("common", ctypes.c_uint32), ("volume", ctypes.c_uint32),
                ("directory", ctypes.c_uint32), ("file", ctypes.c_uint32),
                ("fork", ctypes.c_uint32)]


def decode_private(raw: bytes) -> int | None:
    # length, returned attribute_set_t (five uint32s), private off_t.
    if len(raw) < 32:
        return None
    length, common, volume, directory, file, fork = struct.unpack_from("=6I", raw)
    if length < 32 or length > len(raw) or not common & 0x80000000 or not fork & 8:
        return None
    value = struct.unpack_from("=q", raw, 24)[0]
    return value if value >= 0 else None


_getattrlist = None
if sys.platform == "darwin":
    _getattrlist = ctypes.CDLL(None, use_errno=True).getattrlist
    _getattrlist.argtypes = [ctypes.c_char_p, ctypes.POINTER(AttrList),
                            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    _getattrlist.restype = ctypes.c_int


def private_size(path) -> int | None:
    if _getattrlist is None:
        return None
    attrs = AttrList(5, 0, 0x80000000, 0, 0, 0, 8)
    buf = ctypes.create_string_buffer(32)
    # NOFOLLOW_ANY rejects symlinks in every component, including racing parents.
    if _getattrlist(os.fsencode(path), ctypes.byref(attrs), buf, len(buf), 0x820):
        return None
    return decode_private(buf.raw)
