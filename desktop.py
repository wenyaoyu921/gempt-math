"""Windows entry points. A second launch signals the owner without sharing its URL."""
import argparse
import contextlib
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import sys

APP = Path(__file__).resolve().parent

# Only constant PowerShell code runs. No project names or paths are interpolated into it.
LINK_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$failed = $false
$desc = 'GemPT local console'
$arg = '-E -s ' + [char]34 + $env:GEMPT_SCRIPT + [char]34 + ' --desktop'
foreach ($folder in @('DesktopDirectory','Programs')) {
    try {
        $dir = [Environment]::GetFolderPath([Environment+SpecialFolder]$folder)
        if (-not $dir -or -not [IO.Directory]::Exists($dir)) { throw 'Missing special folder' }
        $file = Join-Path $dir 'GemPT 控制台.lnk'
        $exists = Test-Path -LiteralPath $file
        $link = $shell.CreateShortcut($file)
        if ($exists -and ($link.Description -cne $desc -or $link.Arguments -ne $arg)) {
            throw 'Unmanaged shortcut, kept'
        }
        if ($env:GEMPT_LINK_OP -eq 'remove') {
            if ($exists) { Remove-Item -LiteralPath $file }
            continue
        }
        $link.TargetPath = $env:GEMPT_EXE
        $link.Arguments = $arg
        $link.WorkingDirectory = $env:GEMPT_APP
        $link.Description = $desc
        $link.IconLocation = (Join-Path $env:GEMPT_APP 'web\gempt.ico') + ',0'
        if ($env:GEMPT_EXE -like '*\python.exe') { $link.WindowStyle = 7 }
        else { $link.WindowStyle = 1 }
        $link.Save()
        $saved = $shell.CreateShortcut($file)
        if ($saved.Arguments -ne $arg -or $saved.TargetPath -ne $env:GEMPT_EXE) {
            throw 'Shortcut verification failed'
        }
    } catch {
        Write-Output ('Shortcut unavailable: ' + $folder + ' / ' + $_.Exception.Message)
        $failed = $true
    }
}
if ($failed) { exit 1 }
"""


def interpreter():
    python = Path(sys.executable)
    gui = python.with_name("pythonw.exe")
    return gui if gui.is_file() else python


def shortcuts(operation="install"):
    if operation not in ("install", "remove"):
        raise ValueError("Expected install or remove")
    if sys.platform != "win32":
        return False
    shell = Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    env = dict(os.environ, GEMPT_APP=str(APP), GEMPT_SCRIPT=str(APP/"console.py"),
               GEMPT_EXE=str(interpreter()), GEMPT_LINK_OP=operation)
    result = subprocess.run([str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", LINK_SCRIPT],
                            cwd=APP, env=env, stdin=subprocess.DEVNULL, timeout=25)
    if result.returncode:
        raise ValueError("Check Desktop and Start menu permissions or existing links.")
    print(f"GemPT shortcuts: {operation} OK (Desktop and Start menu).")
    return True


def open_console():
    """MCP receives a receipt only. Do not return the address or inherit MCP pipes."""
    if sys.platform != "win32":
        raise ValueError("Use python console.py on this platform.")
    if not (APP/"config.toml").is_file():
        raise ValueError("Run GemPT-Setup.cmd first.")
    proc = subprocess.Popen([str(interpreter()), "-E", "-s", str(APP/"console.py"), "--desktop"],
                            cwd=APP, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        if proc.wait(timeout=0.6):
            raise ValueError("Console startup failed. Check GemPT-Console.cmd.")
    except subprocess.TimeoutExpired:
        pass
    return {"status":"requested","message":"已请求在本机默认浏览器打开 GemPT，请查看浏览器。"}


class WindowsEvent:
    """Auto-reset event scoped to a logon session and installation. Carries no data."""
    def __init__(self):
        from ctypes import wintypes as wt
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        api.CreateEventW.restype = wt.HANDLE
        api.SetEvent.argtypes = [wt.HANDLE]
        api.CloseHandle.argtypes = [wt.HANDLE]
        api.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        api.WaitForSingleObject.restype = wt.DWORD
        self.api = api
        scope = os.path.normcase(str(APP)+"|"+str(Path.home()))
        name = "Local\\GemPT-Console-" + hashlib.sha256(scope.encode()).hexdigest()
        ctypes.set_last_error(0)
        self.handle = api.CreateEventW(None, False, False, name)
        error = ctypes.get_last_error()
        if not self.handle:
            raise ctypes.WinError(error)
        self.existing = error == 183  # ERROR_ALREADY_EXISTS

    def signal(self):
        if not self.api.SetEvent(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def pending(self):
        return self.api.WaitForSingleObject(self.handle, 0) == 0

    def close(self):
        self.api.CloseHandle(self.handle)


def ensure_console_closed():
    """Do not mix replaced web assets with Python modules still running in memory."""
    if sys.platform != "win32":
        return
    first = True
    while True:
        with contextlib.closing(WindowsEvent()) as event:
            if not event.existing:
                return
            if first:
                event.signal()
                first = False
        # Release our handle before the user exits, so the next check sees the real owner.
        answer = ctypes.windll.user32.MessageBoxW(
            None, "请在浏览器右上角点「退出控制台」并确认，再点「重试」。\n"
                  "仅关闭标签页会让旧后台继续运行。退出控制台会保留任务和项目设置。",
            "GemPT · 请先退出旧控制台", 0x10005)
        if answer != 4:  # IDRETRY
            raise ValueError("Console still open. Exit it and run GemPT-Update.cmd again.")


@contextlib.contextmanager
def instance():
    if sys.platform != "win32":
        yield lambda: False
        return
    with contextlib.closing(WindowsEvent()) as event:
        if event.existing:
            event.signal()
            yield None
        else:
            yield event.pending


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("install", "remove"))
    try:
        if not shortcuts(parser.parse_args().operation):
            sys.exit("Windows only")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
