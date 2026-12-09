import base64
import ctypes
import sys
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(value, *, encrypt):
    if sys.platform != "win32":
        raise OSError("保存密钥需要 Windows 用户加密。")
    source = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    input_blob, output = Blob(len(value), source), Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = api.CryptProtectData if encrypt else api.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(input_blob), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(output.data)


def load_key(encoded):
    if encoded and sys.platform == "win32":
        try:
            return dpapi(base64.b64decode(encoded, validate=True), encrypt=False).decode()
        except (OSError, ValueError):
            pass
    return ""


def encrypted_key(key):
    return base64.b64encode(dpapi(key.encode(), encrypt=True)).decode("ascii")
