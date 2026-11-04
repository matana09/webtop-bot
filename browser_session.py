"""User-supplied WEBTOP session, encrypted for this Windows account."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import os

SESSION_FILE = Path(os.getenv('WEBTOP_SESSION_FILE') or
                    Path(__file__).resolve().parent / 'logs' / 'webtop-session.dpapi')


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(data: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise OSError('Windows account encryption is required')
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), buffer)
    result = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def read_session():
    try:
        return _crypt(SESSION_FILE.read_bytes(), decrypt=True).decode('utf-8')
    except (OSError, UnicodeError):
        return None


def save_session(token):
    encrypted = _crypt(token.encode('utf-8'))
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = SESSION_FILE.with_suffix('.tmp')
    temporary.write_bytes(encrypted)
    temporary.replace(SESSION_FILE)


def discard_session(token):
    # Never remove a newer session imported by the user.
    if read_session() == token:
        SESSION_FILE.unlink(missing_ok=True)
