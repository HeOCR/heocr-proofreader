import sys
import uuid

import pytest

from heocr_proofreader.services.keys import MacKeychain, Memory, WindowsKeychain


def exercise(store):
    value = "invented-secret-for-test"
    assert not store.has("gemini")
    store.set("gemini", value)
    assert store.has("gemini")
    if store.get("gemini") != value:
        raise AssertionError("credential did not round trip")
    if value in repr(store):
        raise AssertionError("credential appeared in representation")
    store.set("gemini", "replacement")
    assert store.get("gemini") == "replacement"
    store.forget("gemini")
    store.forget("gemini")
    assert not store.has("gemini")
    with pytest.raises(ValueError):
        store.set("invalid", value)


def test_memory():
    exercise(Memory())


@pytest.mark.skipif(sys.platform not in ("darwin", "win32"), reason="system credential store only")
def test_system_keychain():
    cls = MacKeychain if sys.platform == "darwin" else WindowsKeychain
    store = cls("HeOCR Proofreader test " + uuid.uuid4().hex)
    try:
        exercise(store)
    finally:
        store.forget("gemini")


def test_invalid_key_has_safe_error():
    value = "invented-secret-" + chr(0xD800)
    with pytest.raises(ValueError) as failure:
        Memory().set("gemini", value)
    if "invented-secret" in str(failure.value):
        raise AssertionError("credential appeared in exception")
