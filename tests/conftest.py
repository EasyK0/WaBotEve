"""Use one Tcl interpreter, as the real launcher does, with isolated test windows."""

import gc

import pytest

try:
    import tkinter as tk
except ImportError:  # Python without Tk (e.g. a Linux server): the bot and panel tests still run
    tk = None
    collect_ignore_glob = ["test_desktop*.py"]


@pytest.fixture(scope="session")
def tk_application():
    if tk is None:
        pytest.skip("Tk is not installed")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()
    gc.collect()


@pytest.fixture
def tk_window(tk_application):
    window = tk.Toplevel(tk_application)
    window.withdraw()
    yield window
    window.destroy()
    # Cancel callbacks owned by the destroyed test window before the next test.
    for callback in tk_application.tk.call("after", "info"):
        tk_application.after_cancel(callback)
    gc.collect()


@pytest.fixture(autouse=True)
def quick_scrypt(request, monkeypatch):
    """The real password settings take a quarter of a second per hash; tests use cheap
    ones unless they are about the settings themselves (marked real_scrypt)."""
    if request.node.get_closest_marker("real_scrypt"):
        return
    from wabot import panel_core

    monkeypatch.setattr(panel_core, "SCRYPT", {"n": 2**10, "r": 8, "p": 1})
