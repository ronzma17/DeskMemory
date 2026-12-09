"""Installed from the Microsoft Store? (12-08)

The Store installs DeskMemory as an MSIX package. Inside a package a few things work
differently, and this file is where the app finds out and does them the package way:

- Start at login: a package can't use the registry Run key (its writes there go to a
  private copy Windows never reads at login). It declares a "StartupTask" in its manifest
  (packaging/msix/AppxManifest.xml) and switches it on/off through WinRT.
- Desktop icon: the Store puts DeskMemory in the Start menu itself; a .lnk pointing into
  C:\\Program Files\\WindowsApps would break at the next update, so we don't make one.
- Updates: the Store updates the app on its own; no "download on GitHub" button.
"""
from __future__ import annotations

import sys

STARTUP_TASK_ID = "DeskMemoryStartup"     # must match TaskId in AppxManifest.xml
APPMODEL_ERROR_NO_PACKAGE = 15700


def is_packaged() -> bool:
    """True when running from an MSIX package (Store install)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None)
        return rc != APPMODEL_ERROR_NO_PACKAGE      # 122 (buffer too small) = we ARE packaged
    except (AttributeError, OSError):              # Windows 7 / no such function
        return False


def _task():
    import asyncio

    from winrt.windows.applicationmodel import StartupTask

    async def get():
        return await StartupTask.get_async(STARTUP_TASK_ID)
    return asyncio.run(get())


def startup_enabled() -> bool:
    from winrt.windows.applicationmodel import StartupTaskState
    try:
        st = _task().state
    except Exception:
        return False
    return st in (StartupTaskState.ENABLED, StartupTaskState.ENABLED_BY_POLICY)


def set_startup(on: bool) -> bool:
    """Switch start-at-login. If the user turned it off in Task Manager > Startup apps,
    Windows won't let an app turn it back on by itself (DISABLED_BY_USER): returns False."""
    import asyncio
    try:
        task = _task()
        if not on:
            task.disable()
            return True

        async def ask():
            return await task.request_enable_async()
        from winrt.windows.applicationmodel import StartupTaskState
        return asyncio.run(ask()) in (StartupTaskState.ENABLED, StartupTaskState.ENABLED_BY_POLICY)
    except Exception:
        return False
