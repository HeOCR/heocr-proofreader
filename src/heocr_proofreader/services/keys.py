"""System credential storage. Keys are never formatted into errors or representations."""
from __future__ import annotations

import sys
import threading

SERVICE = "HeOCR Proofreader"
_NAMES = ("gemini", "claude")


def _name(service: str) -> str:
    if service not in _NAMES:
        raise ValueError("unknown service")
    return service


def _encode_key(key: str) -> bytes:
    # Reject invalid Unicode without constructing an exception containing its value.
    if not isinstance(key, str) or any(0xD800 <= ord(char) <= 0xDFFF for char in key):
        raise ValueError("invalid credential")
    return key.encode("utf-8")


class Memory:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self._lock = threading.RLock()

    def get(self, service: str) -> str | None:
        with self._lock:
            return self._values.get(_name(service))

    def has(self, service: str) -> bool:
        return bool(self.get(service))

    def set(self, service: str, key: str) -> None:
        _encode_key(key)
        with self._lock:
            self._values[_name(service)] = key

    def forget(self, service: str) -> None:
        with self._lock:
            self._values.pop(_name(service), None)


class MacKeychain:
    def __init__(self, label: str = SERVICE) -> None:
        self._label = label
        self._lock = threading.RLock()

    def _query(self, service: str) -> dict:
        import Security as S
        return {S.kSecClass: S.kSecClassGenericPassword, S.kSecAttrService: self._label,
                S.kSecAttrAccount: _name(service)}

    def get(self, service: str) -> str | None:
        import Security as S
        with self._lock:
            query = self._query(service)
            query.update({S.kSecReturnData: True, S.kSecMatchLimit: S.kSecMatchLimitOne})
            status, data = S.SecItemCopyMatching(query, None)
            if status == S.errSecItemNotFound:
                return None
            if status != S.errSecSuccess:
                raise RuntimeError("keychain read failed")
            return bytes(data).decode("utf-8")

    def has(self, service: str) -> bool:
        return bool(self.get(service))

    def set(self, service: str, key: str) -> None:
        import Security as S
        data = _encode_key(key)
        with self._lock:
            query = self._query(service)
            status = S.SecItemUpdate(query, {S.kSecValueData: data})
            if status == S.errSecItemNotFound:
                status, _ = S.SecItemAdd({**query, S.kSecValueData: data}, None)
            if status != S.errSecSuccess:
                raise RuntimeError("keychain write failed")

    def forget(self, service: str) -> None:
        import Security as S
        with self._lock:
            status = S.SecItemDelete(self._query(service))
            if status not in (S.errSecSuccess, S.errSecItemNotFound):
                raise RuntimeError("keychain delete failed")


class WindowsKeychain:
    def __init__(self, label: str = SERVICE) -> None:
        import ctypes
        from ctypes import wintypes

        class Credential(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

        self._ctypes, self._credential, self._label = ctypes, Credential, label
        self._api = ctypes.WinDLL("Advapi32", use_last_error=True)
        self._api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
        self._api.CredReadW.restype = wintypes.BOOL
        self._api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self._api.CredWriteW.restype = wintypes.BOOL
        self._api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._api.CredDeleteW.restype = wintypes.BOOL
        self._api.CredFree.argtypes = [ctypes.c_void_p]
        self._lock = threading.RLock()

    def _target(self, service: str) -> str:
        return self._label + "/" + _name(service)

    def get(self, service: str) -> str | None:
        c = self._ctypes
        with self._lock:
            result = c.POINTER(self._credential)()
            if not self._api.CredReadW(self._target(service), 1, 0, c.byref(result)):
                if c.get_last_error() == 1168:
                    return None
                raise RuntimeError("credential read failed")
            try:
                item = result.contents
                return c.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-8")
            finally:
                self._api.CredFree(result)

    def has(self, service: str) -> bool:
        return bool(self.get(service))

    def set(self, service: str, key: str) -> None:
        c = self._ctypes
        with self._lock:
            data = _encode_key(key)
            blob = (c.c_ubyte * len(data)).from_buffer_copy(data)
            item = self._credential(Type=1, TargetName=self._target(service), CredentialBlobSize=len(data),
                                    CredentialBlob=blob, Persist=2, UserName=_name(service))
            if not self._api.CredWriteW(c.byref(item), 0):
                raise RuntimeError("credential write failed")

    def forget(self, service: str) -> None:
        with self._lock:
            if not self._api.CredDeleteW(self._target(service), 1, 0) and self._ctypes.get_last_error() != 1168:
                raise RuntimeError("credential delete failed")


def system_store():
    if sys.platform == "darwin":
        return MacKeychain()
    if sys.platform == "win32":
        return WindowsKeychain()
    return Memory()
