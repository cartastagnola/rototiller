import base64
import os
import shutil
import subprocess
import sys
import src.CONFtiller as CONF

# Clipboard backends, tried in order. Each entry is (read command, write command).
# The Wayland one is only used when WAYLAND_DISPLAY is set.
_WAYLAND = (['wl-paste', '--no-newline'], ['wl-copy'])
_XCLIP = (['xclip', '-selection', 'clipboard', '-o'], ['xclip', '-selection', 'clipboard', '-i'])
_XSEL = (['xsel', '--clipboard', '--output'], ['xsel', '--clipboard', '--input'])

INSTALL_HINT = "install wl-clipboard (Wayland) or xclip / xsel (X11)"


def _backend():
    """Return the (read, write) commands of the first available clipboard tool,
    or None if there is none."""
    candidates = []
    if os.environ.get('WAYLAND_DISPLAY'):
        candidates.append(_WAYLAND)
    candidates += [_XCLIP, _XSEL]
    for read_cmd, write_cmd in candidates:
        if shutil.which(read_cmd[0]):
            return read_cmd, write_cmd
    return None


def read_clipboard():
    """ Read the clipboard using wl-paste, xclip or xsel.
    Returns:
    - str of the content
    - None if there is an error"""
    backend = _backend()
    if backend is None:
        CONF.logging(CONF.debug_logger, "DEBUG", f"LINUX read_clipboard: no clipboard tool found: {INSTALL_HINT}")
        return None
    try:
        process = subprocess.run(
            backend[0],
            capture_output=True,
            text=True,  # Decode output as text using default encoding
            check=True,  # Raise an exception if the command fails
            timeout=2,
        )
        return process.stdout.strip()
    except Exception as e:
        CONF.logging(CONF.debug_logger, "DEBUG", f'LINUX read_clipboard: An unexpected error occurred while reading the clipboard: {e}')
        return None


def write_osc52(text: str) -> bool:
    """Ask the terminal to put the text in its clipboard (OSC 52). It reaches the clipboard of the
    machine the terminal runs on, also through SSH and tmux (with `set-clipboard on`), where the
    clipboard tools of this machine do not. The terminal does not answer: True when it was sent."""
    try:
        data = base64.b64encode(text.encode()).decode()
        with open('/dev/tty', 'w') as tty:
            tty.write(f"\033]52;c;{data}\a")
        return True
    except OSError:
        return False


def write_clipboard(text: str):
    """ Write the clipboard with OSC 52 (write_osc52) and with wl-copy, xclip or xsel when one
    is there and has a display (not in an SSH session).
    Returns:
    - bool: True if one of them worked, False if both failed
    """
    sent = write_osc52(text)
    backend = _backend()
    if backend is None or not (os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY')):
        if not sent:
            CONF.logging(CONF.debug_logger, "DEBUG", f"LINUX write_clipboard: no clipboard tool found: {INSTALL_HINT}")
        return sent
    try:
        subprocess.run(
            backend[1],
            input=text,  # Provide the text as stdin to the tool
            text=True,   # Ensure the input is handled as text
            check=True,  # Raise an exception if the command fails
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        return True
    except Exception as e:
        if not sent:
            CONF.logging(CONF.debug_logger, "DEBUG", f'LINUX write_clipboard: An unexpected error occurred while writing to clipboard: {e}')
        return sent
