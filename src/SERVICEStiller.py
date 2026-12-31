from __future__ import annotations
import atexit
import hashlib
import json
import os
import signal
import platform
import requests
import shutil
import sys
import socketserver
import subprocess
import time
import csv
import sqlite3
import queue
import traceback
import asyncio
import threading
from concurrent.futures.process import BrokenProcessPool
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta
from pathlib import Path

import ssl
import websockets

import src.UTILStiller as UTILS
import src.DEXtiller as DEX
import src.CATNAMEStiller as CATNAME
import src.WDBtiller as WDB
import src.RPCtiller as RPC
import src.CONFtiller as CONF
from src.CONFtiller import (
    logging, debug_logger, DB_WDB, SQL_TIMEOUT, BTC_FAKETAIL, XCH_FAKETAIL, XCH_MOJO,
    XCH_CUR, CAT_MOJO, USD_CUR)
import src.TYPEStiller as TYPES


SPLASH_RELEASE_API = "https://api.github.com/repos/dexie-space/splash/releases/latest"
SPLASH_MAX_OFFER_BYTES = 120 * 1024


def splash_release_asset(system=None, machine=None):
    """Return the official Splash release asset name for this operating system and CPU."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
    }.get(machine)
    if system == "Windows":
        return f"splash-{arch}.exe" if arch == "amd64" else None
    if system == "Darwin" and arch:
        return f"splash-darwin-{arch}"
    if system == "Linux" and arch:
        return f"splash-linux-{arch}"
    if system == "FreeBSD" and arch == "amd64":
        return "splash-freebsd-amd64"
    return None


def splash_user_data_dir(system=None, environ=None, home=None):
    """A per-user install location that never needs administrator privileges."""
    system = system or platform.system()
    environ = os.environ if environ is None else environ
    home = Path(home or Path.home())
    if system == "Windows":
        base = Path(environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    elif system == "Darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    return base / "rototiller" / "splash"


SPLASH_NAMES = {'splash', 'splash.exe'}  # the program names of Splash, besides the release assets (splash-linux-amd64, ...)
SPLASH_AUTOSTART = 'splash_autostart'  # CONF setting: the user agreed to run Splash with roto (install, or start in the live view)
SERVICES_CONFIGURED = 'services_configured'  # CONF setting: the user confirmed the first-start services setup
SERVICE_BACKGROUND = 'service_background'  # CONF setting: run the background service (LAUNCHtiller services)
SERVICE_LIVE_SCANNERS = 'service_live_scanners'  # CONF setting: live puzzle/TAIL/price/mempool scanners
SERVICE_LOG_ARCHIVE = 'service_chia_log_archive'  # CONF setting: archive rotated chia logs
SERVICE_ONLINE_METADATA = 'service_online_metadata'  # CONF setting: CAT names (1 h) & upstream catalog checks (24 h)
_EXISTING_SERVICE_DBS = ('DBiller_puzzles.db', 'DBiller_prices.db', 'DBiller_tails.db', 'DBiller_splash_offers.db')


def service_enabled(key: str, default: bool = True) -> bool:
    """Whether a service group is enabled in db/user/settings.json."""
    return bool(CONF.load_setting(key, default))


def needs_first_start_setup(db_folder=None, settings_file=None) -> bool:
    """True only for a brand-new unconfigured install (no settings.json, no services_configured,
    and no existing service DBs)."""
    if CONF.load_setting(SERVICES_CONFIGURED, False):
        return False
    sf = Path(CONF.SETTINGS_FILE if settings_file is None else settings_file)
    if sf.exists():
        return False
    folder = Path(CONF.DB_FOLDER if db_folder is None else db_folder)
    if any((folder / name).exists() for name in _EXISTING_SERVICE_DBS):
        return False
    return True


def start_enabled_services():
    """Start the background jobs enabled in db/user/settings.json (plus the lightweight reorg preload)."""
    import src.CHIALOGtiller as CHIALOG
    import src.SCANtiller as SCAN
    import src.PRICEtiller as PRICE
    import src.CATNAMEStiller as CATNAME

    if service_enabled(SERVICE_LOG_ARCHIVE, True):
        try:
            CHIALOG.start_archive_thread()
        except Exception as e:
            logging(debug_logger, "ERROR", f"chia log archive failed to start: {e}")
    try:
        SCAN.open_catalog()  # the puzzles already scanned: also with the live scanners off
    except Exception as e:
        logging(debug_logger, "ERROR", f"the puzzles of the DB are not loaded: {e}")
        UTILS.logging_traceback("start_enabled_services")
    if service_enabled(SERVICE_LIVE_SCANNERS, True):
        try:
            SCAN.start_scanners()
        except Exception as e:
            CONF.logging(CONF.debug_logger, "DEBUG", f'start_enabled_services: puzzle scanners failed to start: {e}')
            UTILS.logging_traceback("start_enabled_services")
        try:
            PRICE.LIVE_SCANNER.start()  # the CAT trades of the new blocks
        except Exception as e:
            CONF.logging(CONF.debug_logger, "DEBUG", f'start_enabled_services: price scanner failed to start: {e}')
            UTILS.logging_traceback("start_enabled_services")
    if service_enabled(SERVICE_BACKGROUND, True):
        try:
            SERVICE.ensure()
        except Exception as e:
            logging(debug_logger, "ERROR", f"SERVICES not started: {e}")
    if service_enabled(SERVICE_ONLINE_METADATA, True):
        try:
            CATNAME.UPDATER.start()
        except Exception as e:
            logging(debug_logger, "ERROR", f"CAT names updater failed to start: {e}")
    WDB.REORG_SCANNER.start()  # preload saved forks and catch up so reorgs opens ready


def is_splash_name(path: str) -> bool:
    name = os.path.basename(path)
    return name in SPLASH_NAMES or (name.startswith('splash-') and name.split('-')[-1].split('.')[0] in ('amd64', 'arm64'))


def outside_splash_processes(proc=None, exclude=()) -> list:
    """The Splash processes running on this machine (Linux: /proc), but the pids in exclude:
    [{'pid', 'hook'}], hook the --offer-hook it was started with (None: it posts its offers
    nowhere). The program must be named like Splash (argument 0), or be a script named like it run
    by python (argument 1): not an argument named splash (init gets the boot option `splash`)"""
    proc = Path(proc or '/proc')
    out = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return out  # no /proc: not Linux
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) in exclude:
            continue
        try:
            args = (entry / 'cmdline').read_bytes().split(b'\0')
        except OSError:
            continue  # gone meanwhile, or not ours to read
        args = [a.decode(errors='replace') for a in args if a]
        if not args or not (is_splash_name(args[0]) or (
                os.path.basename(args[0]).startswith('python') and len(args) > 1 and is_splash_name(args[1]))):
            continue
        hook = None
        for i, arg in enumerate(args):
            if arg == '--offer-hook' and i + 1 < len(args):
                hook = args[i + 1]
            elif arg.startswith('--offer-hook='):
                hook = arg.split('=', 1)[1]
        out.append(dict(pid=int(entry.name), hook=hook))
    return sorted(out, key=lambda p: p['pid'])


class SplashManager:
    """Install and supervise Splash, and receive its incoming-offer HTTP hook."""

    def __init__(self, install_dir=None, db_path=None, config_dir=None, hook_port=None):
        self.install_dir = Path(install_dir or splash_user_data_dir())
        self.hook_port = CONF.SPLASH_HOOK_PORT if hook_port is None else hook_port
        self.db_path = Path(db_path or CONF.DB_SPLASH)
        self.config_dir = Path(config_dir or CONF.DB_SPLASH_DATA)
        self.binary_name = splash_release_asset()
        self.process = None
        self.server = None
        self.server_thread = None
        self.log_file = None
        self.process_binary = None
        self.on_offer = None
        self.lock = threading.RLock()

    def managed_binary(self):
        """Return Rototiller's private binary, never a system PATH installation."""
        if not self.binary_name:
            return None
        managed = self.install_dir / self.binary_name
        marker = self.install_dir / "version.txt"
        return managed if managed.is_file() and marker.is_file() else None

    def find_binary(self):
        """Prefer a system PATH installation, then Rototiller's private install."""
        system_binary = shutil.which("splash")
        if system_binary:
            return Path(system_binary)
        return self.managed_binary()

    def uninstall(self):
        """Remove only Rototiller-managed executable files and metadata; keep user data."""
        managed = self.managed_binary()
        if managed is None:
            raise RuntimeError("there is no Rototiller-managed Splash installation to remove")

        with self.lock:
            if (self.process is not None and self.process.poll() is None
                    and self.process_binary == managed):
                self.stop()

            managed.unlink()
            (self.install_dir / "version.txt").unlink(missing_ok=True)
            (self.install_dir / f"{self.binary_name}.part").unlink(missing_ok=True)
        return managed

    @staticmethod
    def version(binary):
        result = subprocess.run(
            [str(binary), "--version"], stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=10, check=False,
        )
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout or "Splash could not start").strip())
        return (result.stdout or result.stderr).strip()

    def install(self, progress=None):
        """Download the latest official binary and verify its SHA-256 before installing.

        progress(step, done, total) is called at each step, and while downloading with the
        bytes so far and the size (total is None when the server does not send it)."""
        def report(step, done=None, total=None):
            if progress:
                progress(step, done, total)

        if not self.binary_name:
            raise RuntimeError(f"Splash has no release binary for {platform.system()} / {platform.machine()}")

        request = urllib.request.Request(
            SPLASH_RELEASE_API, headers={"User-Agent": "rototiller-splash-integration"}
        )
        report("finding the latest release")
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.load(response)

        assets = {asset["name"]: asset for asset in release.get("assets", [])}
        asset = assets.get(self.binary_name)
        if asset is None:
            raise RuntimeError(f"Splash release {release.get('tag_name', 'latest')} has no {self.binary_name}")

        self.install_dir.mkdir(parents=True, exist_ok=True)
        download_path = self.install_dir / f"{self.binary_name}.part"
        digest = hashlib.sha256()
        request = urllib.request.Request(
            asset["browser_download_url"], headers={"User-Agent": "rototiller-splash-integration"}
        )
        with urllib.request.urlopen(request, timeout=90) as response, download_path.open("wb") as output:
            total = asset.get("size") or int(response.headers.get("Content-Length") or 0) or None
            done = 0
            report("downloading", done, total)
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                output.write(chunk)
                done += len(chunk)
                report("downloading", done, total)

        expected = asset.get("digest") or ""
        if expected.startswith("sha256:"):
            expected = expected.partition(":")[2].lower()
        else:
            checksum_asset = assets.get(f"{self.binary_name}.sha256")
            if checksum_asset is None:
                download_path.unlink(missing_ok=True)
                raise RuntimeError("Splash release does not publish a SHA-256 checksum")
            checksum_request = urllib.request.Request(
                checksum_asset["browser_download_url"],
                headers={"User-Agent": "rototiller-splash-integration"},
            )
            with urllib.request.urlopen(checksum_request, timeout=30) as response:
                checksum_text = response.read(1024).decode("ascii", errors="replace")
            expected = checksum_text.strip().split()[0].lower()

        report("checking the SHA-256")
        actual = digest.hexdigest()
        if len(expected) != 64 or actual != expected:
            download_path.unlink(missing_ok=True)
            raise RuntimeError("Splash download failed SHA-256 verification")

        if os.name != "nt":
            download_path.chmod(0o755)
        report("installing")
        installed_path = self.install_dir / self.binary_name
        os.replace(download_path, installed_path)
        try:
            version = self.version(installed_path)
        except Exception:
            installed_path.unlink(missing_ok=True)
            raise
        (self.install_dir / "version.txt").write_text(
            f"{release.get('tag_name', 'unknown')}\n{version}\n", encoding="utf-8"
        )
        return installed_path

    @staticmethod
    def _offer_handler():
        class OfferHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/offers":
                    self.send_error(404)
                    return
                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self.send_error(400, "invalid Content-Length")
                    return
                if content_length < 1 or content_length > SPLASH_MAX_OFFER_BYTES:
                    self.send_error(413, "offer body too large or empty")
                    return
                try:
                    payload = json.loads(self.rfile.read(content_length))
                    offer = payload.get("offer") if isinstance(payload, dict) else None
                    if not isinstance(offer, str) or not offer.strip():
                        raise ValueError("missing offer")
                    WDB.save_splash_offer(offer, self.server.db_path, on_unchecked=getattr(self.server, "on_offer", None))
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError, sqlite3.Error):
                    self.send_error(400, "invalid offer payload")
                    return
                except Exception:
                    self.send_error(500, "could not store offer")
                    return
                self.send_response(204)
                self.end_headers()

            def log_message(self, _format, *_args):
                return

        return OfferHandler

    @property
    def hook_url(self):
        """The offer hook of roto: the one Splash is started with, also by hand outside roto"""
        port = self.server.server_address[1] if self.server is not None else self.hook_port
        return f"http://{CONF.SPLASH_HOOK_HOST}:{port}/offers"

    def _notify_offer(self):
        callback = self.on_offer
        if callback is not None:
            try:
                callback()
            except Exception as e:
                logging(debug_logger, "DEBUG", f"Splash offer notify error: {e}")

    def start_receiver(self):
        """Start the localhost-only receiver of the offers (CONF.SPLASH_HOOK_PORT), once. It also
        receives the offers of a Splash started outside roto with --offer-hook hook_url"""
        with self.lock:
            if self.server is not None:
                return self.server.server_address[1]
            WDB.splash_connection(self.db_path).close()
            self.server = ThreadingHTTPServer((CONF.SPLASH_HOOK_HOST, self.hook_port), self._offer_handler())
            self.server.daemon_threads = True
            self.server.db_path = self.db_path
            self.server.on_offer = self._notify_offer
            self.server_thread = threading.Thread(
                target=self.server.serve_forever, name="Splash offer receiver", daemon=True
            )
            self.server_thread.start()
            return self.server.server_address[1]

    def start(self):
        """Start the localhost-only receiver and the managed Splash child process."""
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return self.process.pid
            binary = self.find_binary()
            if binary is None:
                raise RuntimeError("Splash is not installed; choose install Splash from the menu")

            self.start_receiver()
            self.config_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.config_dir / CONF.SPLASH_LOG.name
            UTILS.trim_log(log_path, CONF.SPLASH_LOG_MAX, CONF.SPLASH_LOG_KEEP)
            try:
                self.log_file = log_path.open("ab")
                args = [
                    str(binary),
                    "--offer-hook", self.hook_url,
                    "--identity-file", str(self.config_dir / "identity.json"),
                ]
                options = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": self.log_file,
                    "stderr": subprocess.STDOUT,
                }
                if os.name == "nt":
                    options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self.process = subprocess.Popen(args, **options)
                self.process_binary = binary
            except Exception:
                if self.log_file is not None:
                    self.log_file.close()
                    self.log_file = None
                self.process_binary = None
                raise
            time.sleep(0.1)
            if self.process.poll() is not None:
                return_code = self.process.returncode
                self.stop_process()
                raise RuntimeError(f"Splash exited during startup (status {return_code}); see {log_path}")
            return self.process.pid

    def _stop_receiver(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.server_thread is not None and self.server_thread.is_alive():
            self.server_thread.join(timeout=2)
        self.server_thread = None

    def stop(self):
        """Stop only the Splash process started by this Rototiller instance, and the receiver"""
        with self.lock:
            self.stop_process()
            self._stop_receiver()

    def stop_process(self):
        """Stop only the Splash process started by this Rototiller instance; the receiver stays"""
        with self.lock:
            process = self.process
            self.process = None
            self.process_binary = None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                        process.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
            if self.log_file is not None:
                self.log_file.close()
                self.log_file = None

    def is_running(self):
        process = self.process
        if process is not None and process.poll() is None:
            return True
        if process is not None:
            self.stop_process()
        return False

    def outside_processes(self, proc=None) -> list:
        """The Splash processes this one did not start, see outside_splash_processes"""
        own = {os.getpid()} | ({self.process.pid} if self.process is not None else set())
        return outside_splash_processes(proc, own)


SPLASH_MANAGER = SplashManager()


# EXPLORING: services (internal/services.md)
SERVICE_LOCK = 'services'  # db/runtime/services.lock: held by the service process (LAUNCHtiller services)
SERVICE_LOG = Path('logs') / 'services.log'  # the output of a service started by roto


STARTED_BY_ROTO = 'ROTOTILLER_STARTED_BY_ROTO'  # set by roto in the environment of the service it starts


def started_by_roto() -> bool:
    """In the service: a roto started it (not systemd, not a hand in a terminal)"""
    return os.environ.get(STARTED_BY_ROTO) == '1'


class ServiceProcess:
    """The service seen from roto: whether one runs (its lock), start one in the background when
    roto opens (it goes on after roto is closed), stop one that a roto started, this one or an
    earlier one (the quit banner's turn everything off). A service started by systemd or by hand
    is never stopped"""

    STOP_WAIT = 15  # s for the service to stop (it stops Splash first), then it is killed

    def __init__(self):
        self.lock = UTILS.OwnerLock(SERVICE_LOCK)
        self.process = None  # the service this roto started
        self.message = None

    def running(self) -> bool:
        return self.lock.held()

    def ensure(self):
        """Start the service when none runs. Returns its pid when this call started it"""
        if self.running():
            self.message = f"the service runs (pid {self.lock.owner_pid()})"
            return None
        SERVICE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(SERVICE_LOG, 'ab') as log:
            self.process = subprocess.Popen(
                [sys.executable, '-m', 'src.LAUNCHtiller', 'services'], stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True, cwd=os.getcwd(),
                env={**os.environ, STARTED_BY_ROTO: '1'})
        self.message = f"the service was started by this roto (pid {self.process.pid})"
        logging(debug_logger, "DEBUG", f"SERVICES {self.message}, its output in {SERVICE_LOG}")
        return self.process.pid

    def started_here(self) -> bool:
        """This roto started the service and it still runs"""
        return self.process is not None and self.process.poll() is None

    def roto_started_pid(self):
        """The pid of the running service when a roto started it (this roto, or one before it that
        was closed or crashed), else None: none runs, or systemd or a hand started it. An earlier
        roto's service is known by its status file (started_by_roto), written every few seconds"""
        if self.started_here():
            return self.process.pid
        pid = self.lock.owner_pid()
        if pid is None or not self.running():
            return None
        try:
            state = json.loads(Path(CONF.SERVICES_STATUS).read_text())
        except (OSError, ValueError):
            return None
        if state.get('pid') == pid and state.get('started_by_roto') and time.time() - state.get('at', 0) < 30:
            return pid
        return None

    def stop_started(self) -> bool:
        """Stop the service a roto started (and with it the Splash it runs). False when there is none"""
        pid = self.roto_started_pid()
        if pid is None:
            return False
        if self.started_here():
            self.process.terminate()
            try:
                self.process.wait(self.STOP_WAIT)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        else:  # started by an earlier roto: not our child, its lock says when it is gone
            try:
                os.kill(pid, signal.SIGTERM)
                end = time.time() + self.STOP_WAIT
                while self.running() and time.time() < end:
                    time.sleep(0.2)
                if self.running():
                    os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        logging(debug_logger, "DEBUG", f"SERVICES stopped the service {pid}")
        return True

    def start_service(self) -> str:
        """Start the background service if it is not running."""
        pid = self.ensure()
        if pid is not None:
            return f"service started (pid {pid})"
        return f"service already running (pid {self.lock.owner_pid()})"

    def stop_service(self) -> str:
        """Stop the background service if a roto started it."""
        if not self.running():
            return "service is not running"
        if self.roto_started_pid() is None:
            return "started outside roto (systemd or hand): stop it there"
        self.stop_started()
        return "service stopped"

    def restart(self) -> str:
        """Restart the background service if a roto started it (or start it if stopped)."""
        if self.running():
            if self.roto_started_pid() is None:
                return "started outside roto (systemd or hand): restart it there"
            self.stop_started()
        pid = self.ensure()
        if pid is not None:
            return f"service restarted (pid {pid})"
        return f"service running (pid {self.lock.owner_pid()})"


SERVICE = ServiceProcess()


def splash_wanted() -> bool:
    """Whether the user enabled Splash autostart."""
    return bool(CONF.load_setting(SPLASH_AUTOSTART, False))


def _read_service_job_status(job_key: str):
    try:
        state = json.loads(Path(CONF.SERVICES_STATUS).read_text())
    except (OSError, ValueError):
        return None
    if time.time() - state.get('at', 0) > 30:
        return None
    return (state.get('jobs') or {}).get(job_key)


def splash_turn_on() -> str:
    """Enable Splash autostart and wait briefly for the service to start it."""
    if SPLASH_MANAGER.find_binary() is None:
        return "Splash is not installed"
    CONF.save_setting(SPLASH_AUTOSTART, True)
    if service_enabled(SERVICE_BACKGROUND, True):
        SERVICE.ensure()
    if not SERVICE.running():
        return "Splash enabled: it starts with the service"
    for _ in range(50):
        status = _read_service_job_status('splash') or ''
        if status.startswith(('running', 'using')):
            return status
        time.sleep(0.2)
    status = _read_service_job_status('splash')
    return status or "Splash enabled: waiting for the service"


def splash_turn_off() -> str:
    """Disable Splash autostart and wait briefly for the service to stop it."""
    CONF.save_setting(SPLASH_AUTOSTART, False)
    if not SERVICE.running():
        return "Splash turned off"
    for _ in range(50):
        status = _read_service_job_status('splash') or ''
        if status and not status.startswith('running'):
            return "Splash stopped"
        time.sleep(0.2)
    return "Splash turned off"


def splash_restart() -> str:
    """Stop and start Splash via the service."""
    splash_turn_off()
    return splash_turn_on()


def _index_job_spec(job: str):
    import src.SCANtiller as SCAN
    specs = {
        'tree_index': (SCAN.TREE_INDEX_JOB, Path('logs') / 'tree_index.log'),
        'sb_refingerprint': (SCAN.SB_REFINGERPRINT_JOB, Path('logs') / 'sb_refingerprint.log'),
        'puzzle_cache': (SCAN.PUZZLE_CACHE_JOB, Path('logs') / 'puzzle_cache.log'),
    }
    if job not in specs:
        raise ValueError(f"unknown index job: {job}")
    return specs[job]


def index_job_running(job: str) -> bool:
    """True when the index/cache job holds its owner lock."""
    lock_name, _ = _index_job_spec(job)
    return UTILS.OwnerLock(lock_name).held()


def index_job_start(job: str) -> str:
    """Start an index/cache subprocess detached at low priority."""
    lock_name, log_path = _index_job_spec(job)
    if UTILS.OwnerLock(lock_name).held():
        return f"{job} is already running"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, 'ab') as out:
        out.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} started from services screen\n".encode())
        out.flush()
        subprocess.Popen([sys.executable, '-m', 'src.LAUNCHtiller', job],
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                         preexec_fn=lambda: os.nice(10))
    return f"{job} started"


def index_job_stop(job: str) -> str:
    """Stop a running index/cache subprocess via SIGTERM."""
    lock_name, _ = _index_job_spec(job)
    lock = UTILS.OwnerLock(lock_name)
    pid = lock.owner_pid()
    if not lock.held() or pid is None:
        return f"{job} is not running"
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return f"{job} is not running"
    for _ in range(25):
        if not lock.held():
            return f"{job} stopped"
        time.sleep(0.2)
    return f"{job} (pid {pid}) is still stopping"


def index_job_restart(job: str) -> str:
    """Stop (if running) and start an index/cache subprocess."""
    index_job_stop(job)
    return index_job_start(job)


class SplashJob:
    """Splash in the service, one round every few seconds (LAUNCHtiller services). The offer hook
    of SplashManager listens all the time (CONF.SPLASH_HOOK_PORT), and then:
    - a Splash outside roto that posts to that hook: used, roto does not start its own;
    - a Splash outside roto that posts elsewhere (or nowhere): roto starts its own beside it, with
      the binary installed (two Splash on one machine take a random port each);
    - no Splash outside: roto starts its own only when the user agreed (SPLASH_AUTOSTART: installed
      from the SPLASH tab of the services screen, or started from the live offers view), else it waits.
    The service stops its own Splash when it stops"""

    RETRY = 60  # s before a new start after a failed one

    def __init__(self, manager: 'SplashManager'):
        self.manager = manager
        self.status = 'waiting'
        self.failed_at = 0

    def round(self):
        m = self.manager
        if m.process_binary is not None and not Path(m.process_binary).exists():
            m.stop_process()  # uninstalled from the SPLASH tab while it ran
        try:
            m.start_receiver()
        except OSError as e:
            self.status = f"error: the offer hook can not listen on {m.hook_url}: {e}"
            return
        outside = m.outside_processes()
        posting = [p for p in outside if p['hook'] == m.hook_url]
        others = [p for p in outside if p['hook'] != m.hook_url]
        beside = (f" | beside the Splash outside roto (pid {', '.join(str(p['pid']) for p in others)})"
                  if others else '')
        if m.is_running():
            if not others and not CONF.load_setting(SPLASH_AUTOSTART, False):
                m.stop_process()
                self.status = 'waiting: start it in services, network services'
                return
            self.status = f"running (pid {m.process.pid}) | {WDB.splash_offer_count():,} saved offers{beside}"
            return
        if posting:
            self.status = (f"using the Splash outside roto (pid {posting[0]['pid']}), it posts to roto's hook | "
                           f"{WDB.splash_offer_count():,} saved offers")
            return
        if not others and not CONF.load_setting(SPLASH_AUTOSTART, False):
            self.status = 'waiting: start it in services, network services'
            return
        if m.find_binary() is None:
            self.status = 'not installed: install it in services, network services'
            return
        if time.time() - self.failed_at < self.RETRY:
            return
        try:
            pid = m.start()
            self.status = f"running (pid {pid}) | {WDB.splash_offer_count():,} saved offers{beside}"
        except Exception as e:
            self.failed_at = time.time()
            self.status = f"error: {e}"


class _WakeEvent:
    """Flag event that also signals a shared wakeup Event so block wakes and new-offer wakes never mask each other."""

    def __init__(self, shared: threading.Event):
        self._flag = threading.Event()
        self._shared = shared

    def set(self):
        self._flag.set()
        self._shared.set()

    def clear(self):
        self._flag.clear()

    def is_set(self) -> bool:
        return self._flag.is_set()


class SplashOfferJob:
    """The state of the saved Splash offers, in a thread of the service: when a new offer arrives
    (wake_new_offers), it reads and checks the new offers right away; at each new block (wake,
    set by SCAN.wake_on_block) or every CONF.SERVICE_FALLBACK_DELAY, it reads the offers not read
    yet (WDB.read_new_splash_offers: the first time, every offer saved before, a few minutes), then
    checks the ones not ended on chain (WDB.check_splash_offers: taken, cancelled, expired) and links
    each ended one to its bundle (the spend bundle DB). Between two blocks, every MEMPOOL_EVERY
    seconds, it marks the offers being taken in the mempool (WDB.mark_splash_takings). The offers
    are read in a worker process: chia's offer code panics in a thread (WDB.read_new_splash_offers_at)"""

    BATCH = 500  # offers read per transaction: the screens read the DB between two
    MEMPOOL_EVERY = 5  # s between two looks at the pending bundles of the mempool recorder

    def __init__(self, db_path=None):
        self.db_path = db_path
        self._wakeup = threading.Event()
        self.wake = _WakeEvent(self._wakeup)
        self.new_offers = _WakeEvent(self._wakeup)
        self.stopping = threading.Event()
        self.delay = CONF.SERVICE_FALLBACK_DELAY
        self.status = 'waiting for its first round'
        self.thread = None
        self.pool = None  # the worker process that reads the offers, made at the first round

    def wake_new_offers(self):
        self.new_offers.set()

    def start(self):
        self.thread = threading.Thread(target=self.run, name='splash offers', daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self._wakeup.set()
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)

    def read_batch(self) -> int:
        if self.pool is None:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            self.pool = ProcessPoolExecutor(1, mp_context=mp.get_context('spawn'),
                                            initializer=UTILS.end_with_parent, initargs=(os.getpid(),))
        return self.pool.submit(WDB.read_new_splash_offers_at, self.db_path or CONF.DB_SPLASH, self.BATCH).result()

    def sb_connection(self):
        """The spend bundle DB, read only; None while the mempool recorder has not made it"""
        if not Path(CONF.DB_SB).exists():
            return None
        return sqlite3.connect(f"file:{CONF.DB_SB}?mode=ro", uri=True, timeout=CONF.SQL_TIMEOUT)

    def mempool_round(self):
        sb = self.sb_connection()
        if sb is None:
            return {}
        conn = WDB.splash_connection(self.db_path)
        try:
            return WDB.mark_splash_takings(conn, sb)
        finally:
            conn.close()
            sb.close()

    def round(self, only_new: bool = False):
        conn = WDB.splash_connection(self.db_path)
        node = None
        sb = None
        try:
            read = 0
            while not self.stopping.is_set():
                n = self.read_batch()
                if not n:
                    break
                read += n
                left = conn.execute("SELECT COUNT(*) FROM splash_offers WHERE status IS NULL AND offered IS NULL").fetchone()[0]
                if left:
                    self.status = f"reading the saved offers: {read:,} read, {left:,} to read"
            if only_new and not read:
                if conn.execute("SELECT 1 FROM splash_offers WHERE offered IS NOT NULL AND status IS NULL LIMIT 1").fetchone() is None:
                    return {}
            node = sqlite3.connect(CONF.DB_BLOCKCHAIN_RO, uri=True, timeout=60)
            sb = self.sb_connection()
            import src.SCANtiller as SCAN  # not at the top: SCANtiller imports TYPEStiller, which imports this module
            blocks, refs = {}, {}

            def block_spends(height):  # coin id -> solution, None when the block can not be read
                if height not in blocks:
                    try:
                        blocks[height] = {c: bytes(s.solution) for c, s in SCAN.spends_at_height(node, height, refs).items()}
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"SPLASH OFFERS block {height} not read: {e}")
                        blocks[height] = None
                return blocks[height]

            def block_solutions(height):
                spends = block_spends(height)
                return None if spends is None else list(spends.values())

            def coin_solution(height, coin_id):
                return (block_spends(height) or {}).get(coin_id)
            counts = WDB.check_splash_offers(conn, node, block_solutions, sb, coin_solution, only_new=only_new)
            by_status = WDB.splash_storage_stats(conn)['by_status']
            self.status = (f"checked at {time.strftime('%H:%M')}: " +
                           ', '.join(f"{by_status.get(s, 0):,} {s}" for s in WDB.SPLASH_STATUSES[:4] + ('expired',)) +
                           (f" | {read:,} new read" if read else ''))
            return counts
        finally:
            conn.close()
            if node is not None:
                node.close()
            if sb is not None:
                sb.close()

    def run(self):
        last_round = 0
        while not self.stopping.is_set():
            self._wakeup.clear()
            full = self.wake.is_set() or time.time() - last_round >= self.delay
            has_new = self.new_offers.is_set()
            self.wake.clear()
            self.new_offers.clear()
            try:
                if full:
                    last_round = time.time()
                    self.round()
                elif has_new:
                    self.round(only_new=True)
                self.mempool_round()
            except BaseException as e:  # also a panic of chia_rs: the job goes on at the next round
                UTILS.logging_traceback("SPLASH OFFERS")
                self.status = f"error: {e}"
                if self.pool is not None and isinstance(e, BrokenProcessPool):
                    self.pool = None
            self._wakeup.wait(self.MEMPOOL_EVERY)


class EventServer:
    """The event socket of the service: the events of the events DB (WDB.events_after) pushed to
    every client, as JSON lines, on a local TCP port (CONF.EVENTS_HOST, CONF.EVENTS_PORT).

    A client may send one line first, {"after": N}: the events after id N come first (none is
    missed after a reconnection); without it, only the new ones. The server answers
    {"type": "hello", "after": N}, then one line per event, {"id", "type", "height", "time",
    "data"}, and {"type": "ping"} after PING seconds without events. It reads the table, so it
    also sends the events a roto wrote while it owned a scanner"""

    POLL = 0.5  # s between two reads of the table
    PING = 30  # s without events before a ping
    FIRST_LINE_WAIT = 1  # s the server waits for the {"after": N} line

    def __init__(self, host=None, port=None, db_path=None):
        self.address = (host or CONF.EVENTS_HOST, CONF.EVENTS_PORT if port is None else port)
        self.db_path = db_path
        self.server = None
        self.thread = None
        self.stopping = threading.Event()

    def start(self):
        events = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                after = None
                self.request.settimeout(events.FIRST_LINE_WAIT)
                try:
                    line = self.rfile.readline(4096)
                    if line.strip():
                        after = int(json.loads(line)['after'])
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                self.request.settimeout(30)
                conn = WDB.events_connection(events.db_path)
                try:
                    if after is None:
                        after = WDB.last_event_id(conn=conn)
                    self.send(dict(type='hello', after=after))
                    quiet_since = time.time()
                    while not events.stopping.is_set():
                        rows = WDB.events_after(after, conn=conn)
                        for event in rows:
                            self.send(event)
                            after = event['id']
                        if rows:
                            quiet_since = time.time()
                        elif time.time() - quiet_since > events.PING:
                            self.send(dict(type='ping'))
                            quiet_since = time.time()
                        if len(rows) < 500:
                            events.stopping.wait(events.POLL)
                except OSError:
                    pass  # the client went away
                finally:
                    conn.close()

            def send(self, obj):
                self.wfile.write((json.dumps(obj, sort_keys=True) + "\n").encode())
                self.wfile.flush()

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(self.address, Handler)
        self.address = self.server.server_address
        self.thread = threading.Thread(target=self.server.serve_forever, name='event socket', daemon=True)
        self.thread.start()
        return self.address

    def stop(self):
        self.stopping.set()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def stop_splash():
    SPLASH_MANAGER.stop()


atexit.register(stop_splash)



# dexi api
def loadAllTickers():
    r = requests.get('https://api.dexie.space/v2/prices/tickers')
    tickers = json.loads(r.text)["tickers"]
    return tickers


def write_prices(name, prices):
    name += '.csv'
    with open(name, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(['timestamps', 'value'])
        writer.writerows([[UTILS.convert_ts_to_date(key), value] for key, value in prices.items()])


class DaemonThreadPool:
    def __init__(self, max_workers=2, thread_name_prefix="worker"):
        self._queue = queue.Queue()
        self._workers = []
        for i in range(max_workers):
            t = threading.Thread(
                target=self._worker_loop,
                name=f"{thread_name_prefix}_{i}",
                daemon=True
            )
            t.start()
            self._workers.append(t)

    def _worker_loop(self):
        while True:
            fn, args = self._queue.get()
            try:
                fn(args)
            except Exception as e:
                # logged, not printed: a print would write over the curses screen
                logging(debug_logger, "ERROR", f"DAEMON callback {getattr(fn, '__qualname__', fn)} failed: {e}")
                UTILS.logging_traceback('DAEMON callback')
            finally:
                self._queue.task_done()

    def submit(self, fn, args):
        self._queue.put((fn, args))


class SocketDispatcher:
    def __init__(self):
        # A dictionary to store lists of callbacks for different events
        self._events = {event: [] for event in TYPES.DaemonEvent}
        self._oneshot_events = {event: [] for event in TYPES.DaemonEvent}
        # Use our custom pool which doesn't hang on exit
        self._executor = DaemonThreadPool(max_workers=2, thread_name_prefix="dispatcher_worker")
        # the connection to the daemon (DaemonWebSocketClient.create_and_run_client), for the status lines
        self.connected = False
        self.last_message_at = None
        self.connection_error = None

    def subscribe(self, event_name: TYPES.DaemonEvent, callback: callable):
        if event_name not in self._events:
            self._events[event_name] = []
        self._events[event_name].append(callback)

    def subscribe_once(self, sub_name: str, event_name: TYPES.DaemonEvent, callback: callable):
        if event_name not in self._events:
            self._events[event_name] = []

        # Already subscribed, do nothing
        for name, _ in self._oneshot_events[event_name]:
            if sub_name == name:
                return

        self._oneshot_events[event_name].append((sub_name, callback))

    def dispatch(self, data):
        event_name = TYPES.DaemonEvent.from_str(data['command'])
        if event_name:
            for callback in self._events[event_name]:
                #callback(data)
                self._executor.submit(callback, data)

            oneshot_callbacks = list(self._oneshot_events[event_name])
            self._oneshot_events[event_name] = []

            for _, callback in oneshot_callbacks:
                #callback(data)
                self._executor.submit(callback, data)

## --- Define your reactions (Service functions) ---
#def update_db(data):
#    print(f"DB Service: Writing block {data['height']} to SQL")
#
#def update_ui(data):
#    print(f"UI Service: Refreshing screen for block {data['height']}")
#
#def handle_error(data):
#    print(f"Alert: Connection lost! Error: {data['msg']}")
#
## --- Setup ---
#dispatcher = SocketDispatcher()
#
## Register services to specific events
#dispatcher.subscribe("new_block", update_db)
#dispatcher.subscribe("new_block", update_ui)
#dispatcher.subscribe("socket_error", handle_error)
#
## --- When the socket receives data ---
## If a block arrives:
#dispatcher.dispatch("new_block", {"height": 1500000, "hash": "abc..."})
#
## If the connection drops:
#dispatcher.dispatch("socket_error", {"msg": "Timeout"})
#


class DaemonWebSocketClient():

    @staticmethod
    def create_ssl_context(cert_path: str, key_path: str) -> ssl.SSLContext:
        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_context.load_cert_chain(certfile=cert_path, keyfile=key_path)
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        return ssl_context

    def __init__(self, socket_dispatcher: SocketDispatcher):
        self.ssl_context = self.create_ssl_context(CONF.DAEMON_CERT, CONF.DAEMON_KEY)
        self.uri = f"wss://{CONF.DAEMON_HOST}:{CONF.DAEMON_PORT}"
        self.ws = None
        self.peak = 0
        self.socket_dispatcher = socket_dispatcher

    async def __aenter__(self):
        """Logic for 'async with' entry"""
        self.ws = await websockets.connect(self.uri, ssl=self.ssl_context)
        logging(debug_logger, "DEBUG", "DAEMON connected")

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Logic for 'async with' exit"""
        if self.ws:
            await self.ws.close()
            logging(debug_logger, "DEBUG", "DAEMON connection closed")

    async def subscribe_metrics(self):
        """Subscriby to deafault chia feeds"""
        # wallet_ui:
        # metrics: {'sync_changed', 'new_signage_point', 'block', 'coin_added', 'farming_info', 'get_blockchain_state', 'register_service', 'new_farming_info', 'add_connection', 'signage_point', 'close_connection'}
        msg = {
            "destination": "daemon",
            "command": "register_service",
            "request_id": "roto_metrics",
            "origin": "",
            "data": {"service": 'metrics'}}
        await self.ws.send(json.dumps(msg))

    async def receive_messages(self):
        """Handle incoming messages"""

        async for message in self.ws:
            data = json.loads(message)
            self.socket_dispatcher.last_message_at = time.time()

            logging(debug_logger, "DEBUG", f"DAEMON {datetime.now()}: daemon → {data['command']}")

            try:
                self.socket_dispatcher.dispatch(data)

                if data.get("command") == "get_blockchain_state":
                    state = data["data"]["blockchain_state"]
                    if state:
                        height = state.get("peak", {}).get("height")

                        #if height != LAST_HEIGHT:
                        #    LAST_HEIGHT = height
                        logging(debug_logger, "DEBUG", f"{datetime.now()}: COW Peak → {height}")
            except Exception as e:
                CONF.logging(CONF.debug_logger, "DEBUG", f'SERVICES receive_messages: {e}')
                logging(debug_logger, "DEBUG", f"UPDAYTE GRACHE TIMO TRHE BIG ONE LOAD OUT exc {e}")
                logging(debug_logger, "DEBUG", f"UPDATE GRACHE TIMO LOAD edarbello {data}")
                text = traceback.format_exc()
                text = text.replace("\n", "")
                logging(debug_logger, "DEBUG", f"UPDATE GRACHE TIMO LOAD irogram exc {text}")
                time.sleep(2)

    async def poll_blockchain_state(self, poll_interval):
        """POLL test: Continuously send requests"""

        # REGISTER FIRST ---
        # ONLY -> only if you poll messages
        registration_msg = {
            "command": "register_service",
            "data": {"service": "rototiller"},
            "destination": "daemon",
            "origin": "rototiller",
            "request_id": "initial_reg"
        }
        await self.ws.send(json.dumps(registration_msg))

        # Wait a moment for the daemon to acknowledge
        response = await self.ws.recv()
        logging(debug_logger, "DEBUG", f"DAEMON Registration poll chain state. Response: {response}")

        while True:

            msg = {
                "command": "get_blockchain_state",
                "data": {},
                "origin": "botola",
                "request_id": 'abo11',
                "ack": False,
                "destination": "chia_full_node",
            }
            await self.ws.send(json.dumps(msg))

            await asyncio.sleep(poll_interval)

    async def poll_services(self, poll_interval):
        """POLL test: Continuously send requests"""
        while True:

            msg = {
                "command": "running_services",
                "data": {},
                "request_id": "moon",
                "origin": "client",
                "destination": "daemon",
            }
            await self.ws.send(json.dumps(msg))

            await asyncio.sleep(poll_interval)

    RECONNECT_FIRST, RECONNECT_MAX = 2, 60  # s: the wait before a new connection doubles up to the max

    @staticmethod
    def create_and_run_client(socket_dispatcher: SocketDispatcher, stop: threading.Event = None):
        """Connect to the daemon and dispatch its messages; when the connection drops (the node
        restarts, the daemon is not up yet) connect again, after a wait that grows up to
        RECONNECT_MAX. It runs until stop is set, in its own thread"""
        async def bunny_the_daemon():
            async with DaemonWebSocketClient(socket_dispatcher) as client:
                socket_dispatcher.connected, socket_dispatcher.connection_error = True, None
                await asyncio.gather(
                    client.subscribe_metrics(),
                    client.receive_messages(),
                )

        wait = DaemonWebSocketClient.RECONNECT_FIRST
        while stop is None or not stop.is_set():
            started = time.time()
            try:
                asyncio.run(bunny_the_daemon())
                socket_dispatcher.connection_error = 'the daemon closed the connection'
            except Exception as e:
                socket_dispatcher.connection_error = str(e) or type(e).__name__
            socket_dispatcher.connected = False
            if time.time() - started > DaemonWebSocketClient.RECONNECT_MAX:
                wait = DaemonWebSocketClient.RECONNECT_FIRST  # it was up for a while: a new drop
            logging(debug_logger, "DEBUG", f"DAEMON disconnected ({socket_dispatcher.connection_error}), "
                                           f"connecting again in {wait} s")
            if stop is not None:
                stop.wait(wait)
            else:
                time.sleep(wait)
            wait = min(wait * 2, DaemonWebSocketClient.RECONNECT_MAX)



def convert_historic_price_to_currency(historic_timestamp_ref_coin, historic_price_ref_coin,
                                       historic_timestamp_target_coin, historic_price_target_coin,
                                       invert_target_coin=False):
    """Convert historic price of a pair using another pair with a coin in common.
    EG:
    ref_coin= BTC_USD
    target_coin = XCH_USD
    convert the the XCH_USD pair to XCH_BTC
    """

    # TODO: set a threshold for the time diff, for which, if exceeded discard the data
    # TODO: use bisect instead of the while to find the best insertion point

    len_ref_coin_ts = len(historic_timestamp_ref_coin)
    u = 0
    new_historic_price_target_coin = []
    new_timestamps = []
    for n, i in enumerate(historic_timestamp_target_coin):
        #diff = abs(i - historic_timestamp_ref_coin[u])
        #while u < (len_ref_coin_ts - 1):
        #    next_diff = abs(i - historic_timestamp_ref_coin[u + 1])
        #    if next_diff >= diff:
        #        break
        #    u += 1

        u = UTILS.binary_search_l(historic_timestamp_ref_coin, i)
        if u >= len_ref_coin_ts - 1:
            u = len_ref_coin_ts - 1
        elif abs(i - historic_timestamp_ref_coin[u]) < abs(i - historic_timestamp_ref_coin[u + 1]):
            pass
        else:
            u += 1

        price_ref_coin = historic_price_ref_coin[u]
        if invert_target_coin:
            price_ref_coin = 1 / historic_price_ref_coin[u]

        new_historic_price_target_coin.append(historic_price_target_coin[n] * price_ref_coin)
        new_timestamps.append(historic_timestamp_target_coin[n])

    return dict(zip(new_timestamps, new_historic_price_target_coin))


def convert_historic_price_to_currency_DEB(historic_timestamp_ref_coin, historic_price_ref_coin,
                                           historic_timestamp_target_coin, historic_price_target_coin,
                                           invert_target_coin=False, name="memento"):
    """Convert historic price of a pair using another pair with a coin in common.
    EG:
    ref_coin= BTC_USD
    target_coin = XCH_USD
    convert the the XCH_USD pair to XCH_BTC
    """

    # TODO: set a threshold for the time diff, for which, if exceeded discard the data
    # TODO: use bisect instead of the while to find the best insertion point

    len_ref_coin_ts = len(historic_timestamp_ref_coin)
    u = 0
    new_historic_price_target_coin = []
    new_timestamps = []
    name += '.csv'
    with open(name, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(['target', 'target', 'ref', 'ref', 'ref', 'calculated'])
        writer.writerow(['date', 'price', 'date', 'price', 'original price', 'calculated price'])
        for n, i in enumerate(historic_timestamp_target_coin):
            u = UTILS.binary_search_l(historic_timestamp_ref_coin, i)
            if u >= len_ref_coin_ts - 1:
                u = len_ref_coin_ts - 1
            elif abs(i - historic_timestamp_ref_coin[u]) < abs(i - historic_timestamp_ref_coin[u + 1]):
                pass
            else:
                u += 1

            price_ref_coin = historic_price_ref_coin[u]
            if invert_target_coin:
                price_ref_coin = 1 / historic_price_ref_coin[u]

            new_historic_price_target_coin.append(historic_price_target_coin[n] * price_ref_coin)
            new_timestamps.append(historic_timestamp_target_coin[n])
            the_row = [UTILS.convert_ts_to_date(historic_timestamp_target_coin[n]), historic_price_target_coin[n], UTILS.convert_ts_to_date(historic_timestamp_ref_coin[u]), price_ref_coin, historic_price_ref_coin[u], historic_price_target_coin[n] * price_ref_coin]
            writer.writerow(the_row)

        writer.writerow([])
        ts = [[UTILS.convert_ts_to_date(i), 'empty'] for i in historic_timestamp_ref_coin]

        writer.writerows(ts)

    return dict(zip(new_timestamps, new_historic_price_target_coin))


# fetch coin data
def fetch_coin_data(data_lock, coins_data, tail):
    # TODO: rename fetch_cat_data
    "fetch data for a coin"

    logging(debug_logger, "DEBUG", f"fetching CAT's data with tail: {tail}")

    try:

        if tail in coins_data:
            last_update = coins_data[tail].local_timestamp
            if not last_update:
                last_update = 0
            diff = datetime.now().timestamp() * 1000 - last_update
            if diff < (60 * 1000):
                logging(debug_logger, "DEBUG", f"fetching CAT's data with tail: {tail}, already recorded")
                return

        current_price = DEX.get_current_price_from_tail(tail)
        historic_price, historic_timestamp = DEX.getHistoricPriceFromTail(tail, 7)
        end = datetime.now()
        begin = int((end - timedelta(days=7)).timestamp())
        conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)

        for price, ts in zip(historic_price, historic_timestamp):
            WDB.insert_price(conn, tail, ts, price, XCH_CUR)
        conn.close()

        if len(historic_price) == 0:
            historic_price.append(current_price)
            historic_timestamp.append(int(datetime.now().timestamp() * 1000))

        with data_lock:
            if tail not in coins_data:
                coins_data[tail] = TYPES.CoinPriceData()
                coins_data[tail].tail = tail
            current_price_chia = coins_data[XCH_FAKETAIL].current_price_currency
            historic_timestamp_chia = list(coins_data[XCH_FAKETAIL].historic_price_currency.keys())
            historic_price_chia = list(coins_data[XCH_FAKETAIL].historic_price_currency.values())

            coins_data[tail].local_timestamp = datetime.now().timestamp() * 1000
            coins_data[tail].current_price = current_price
            coins_data[tail].current_price_currency = current_price * current_price_chia
            coins_data[tail].current_price_date = int(datetime.now().timestamp() * 1000)
            coins_data[tail].historic_price = dict(zip(historic_timestamp, historic_price))


            historic_price_currency = convert_historic_price_to_currency(
                historic_timestamp_chia, historic_price_chia,
                historic_timestamp, historic_price)

            coins_data[tail].historic_price_currency = historic_price_currency
            coins_data[tail].historic_range_price_data = (begin, end)

    except Exception as e:
        logging(debug_logger, "DEBUG", f"fetching coindata error {tail}")
        logging(debug_logger, "DEBUG", f"Balance error. Exception: {e}")
        logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")
        UTILS.logging_traceback("SERVICES fetch_coin_data")


def fetch_btc_data(data_lock, coins_data):
    "fetch btc price"
    logging(debug_logger, "DEBUG", "fetching btc's price")

    with data_lock:
        if BTC_FAKETAIL in coins_data:
            last_update = coins_data[BTC_FAKETAIL].local_timestamp
            if not last_update:
                last_update = 0
            diff = datetime.now().timestamp() * 1000 - last_update
            if diff < (60 * 1000):
                logging(debug_logger, "DEBUG", "fetching btc's data: already in")
                return

        # retrive last 7 days
        currency = 'usd'
        days = '7'
        btc_cg_id = 'bitcoin'

        # Construct the API URL
        url = f"https://api.coingecko.com/api/v3/coins/{btc_cg_id}/market_chart?vs_currency={currency}&days={days}"

        # Send the request to CoinGecko API
        response = requests.get(url)

        # Parse the JSON response
        data = response.json()

        # Extract relevant information (e.g., prices over the last 7 days)
        prices = data['prices']
        current_price = prices[-1]
        historic_timestamp = []
        historic_price = []
        conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
        for i in prices:
            ts = i[0]
            p = i[1]
            historic_timestamp.append(ts)
            historic_price.append(p)
            # save on the DB
            WDB.insert_price(conn, BTC_FAKETAIL, ts, p, USD_CUR)
        conn.close()

        if BTC_FAKETAIL not in coins_data:
            coins_data[BTC_FAKETAIL] = TYPES.CoinPriceData()
            coins_data[BTC_FAKETAIL].tail = BTC_FAKETAIL

        coins_data[BTC_FAKETAIL].local_timestamp = datetime.now().timestamp() * 1000
        coins_data[BTC_FAKETAIL].current_price = 1
        coins_data[BTC_FAKETAIL].current_price_currency = current_price[1]
        coins_data[BTC_FAKETAIL].current_price_date = current_price[0]
        coins_data[BTC_FAKETAIL].historic_price = dict(zip(historic_timestamp,
                                                       [1] * len(historic_price)))
        coins_data[BTC_FAKETAIL].historic_price_currency = dict(zip(historic_timestamp,
                                                                historic_price))
        end = datetime.now()
        begin = int((end - timedelta(days=7)).timestamp())
        coins_data[BTC_FAKETAIL].historic_range_price_data = (begin, end)


def fetch_chia_data(data_lock, coins_data):
    "fetch data for a coin"

    logging(debug_logger, "DEBUG", "fetching chia's data")

    try:
        # lock now to be sure chia is the first entry and it is available for later entries
        with data_lock:

            chia_id = XCH_FAKETAIL

            if chia_id in coins_data:
                last_update = coins_data[chia_id].local_timestamp
                diff = datetime.now().timestamp() * 1000 - last_update
                if diff < (60 * 1000):
                    logging(debug_logger, "DEBUG", "fetching chia's data: already in")
                    return

            # retrive last 7 days
            currency = 'usd'
            days = '7'
            chia_cg_id = 'chia'

            # Construct the API URL
            url = f"https://api.coingecko.com/api/v3/coins/{chia_cg_id}/market_chart?vs_currency={currency}&days={days}"

            # Send the request to CoinGecko API
            response = requests.get(url)

            # Parse the JSON response
            data = response.json()

            # Extract relevant information (e.g., prices over the last 7 days)
            prices = data['prices']
            current_price = prices[-1]
            historic_timestamp = []
            historic_price = []
            conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
            for i in prices:
                ts = i[0]
                p = i[1]
                historic_timestamp.append(ts)
                historic_price.append(p)
                # save on the DB
                WDB.insert_price(conn, XCH_FAKETAIL, ts, p, USD_CUR)
            conn.close()

            if chia_id not in coins_data:
                coins_data[chia_id] = TYPES.CoinPriceData()
                coins_data[chia_id].tail = chia_id

            coins_data[chia_id].local_timestamp = datetime.now().timestamp() * 1000
            coins_data[chia_id].current_price = 1
            coins_data[chia_id].current_price_currency = current_price[1]
            coins_data[chia_id].current_price_date = current_price[0]
            coins_data[chia_id].historic_price = dict(zip(historic_timestamp,
                                                          [1] * len(historic_price)))
            coins_data[chia_id].historic_price_currency = dict(zip(historic_timestamp,
                                                                   historic_price))
            end = datetime.now()
            begin = int((end - timedelta(days=7)).timestamp())
            coins_data[chia_id].historic_range_price_data = (begin, end)

    except Exception as e:
        logging(debug_logger, "DEBUG", f"fetching chia coindata error from coin geko")
        logging(debug_logger, "DEBUG", f"Balance error. Exception: {e}")
        logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")
        UTILS.logging_traceback("SERVICES fetch_chia_data")


def fetch_addresses(data_lock, fingerprint: int, pk_state_id: int):
    """Fetch addresses for each fingerprints until the last FREE_ADD addresses are unused"""
    ### to implement the logic to load until last 100 are unused
    conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
    non_observer = False
    logging(debug_logger, "DEBUG", "fetching addresses from daemon")
    response = RPC.call_rpc_daemon("get_wallet_addresses", fingerprints=[fingerprint], index=0, count=1000, non_observer_derivation=non_observer)
    adds = response[str(fingerprint)]
    # pk_state_id = WDB.retrive_pk(conn, fingerprint)[0]

    for a in adds:
        WDB.insert_address(conn, pk_state_id, a['hd_path'], a['address'], non_observer)
        logging(debug_logger, "DEBUG", f"added adx with path {a['hd_path']} of finger: {fingerprint} to the db")


def load_WDB_data(conn, fingers_state, fingers_list, coins_data, finger_active):
    """Load all wallet and asset data from the db"""
    # TODO: move to DBtiller?
    #### laod key ####
    pk_states = WDB.retrive_all_pks(conn)

    for state in pk_states:
        new_pk = TYPES.PkState()
        new_pk.fingerprint = state['fingerprint']
        new_pk.pk = state['public_key']
        new_pk.label = state["label"]
        fingers_list.append(new_pk.fingerprint)
        fingers_state.append(new_pk)

    #### load wallets ####

    for finger in fingers_list:

        pk_state_id = WDB.retrive_pk(conn, finger)[0]
        logging(debug_logger, "DEBUG", f"finger {finger}")
        idx = fingers_list.index(finger)
        wallets = fingers_state[idx].wallets

        db_wallets = WDB.retrive_wallets_by_pk_state_id(conn, pk_state_id)

        for db_w in db_wallets:
            tail = db_w['tail']
            mojo = CAT_MOJO
            if tail == XCH_FAKETAIL:
                mojo = XCH_MOJO
            wallet: TYPES.WalletState = TYPES.WalletState()
            wallet.confirmed_wallet_balance = db_w['confirmed_wallet_balance'] / mojo
            wallet.spendable_balance = db_w['spendable_balance'] / mojo
            wallet.unspent_coin_count = db_w['unspent_coin_count']
            # load asset data
            asset = WDB.retrive_asset(conn, tail)
            if asset:
                wallet.name = asset['name']
                wallet.ticker = asset['ticker']
                wallets[tail] = wallet

            #### load used tails ####
            if tail not in coins_data:
                coins_data[tail] = TYPES.CoinPriceData()
                coins_data[tail].tail = tail


        # load btc prices
        tail = BTC_FAKETAIL
        coins_data[tail] = TYPES.CoinPriceData()
        coins_data[tail].tail = tail
        prices = WDB.retrive_price_tail_currency(conn, tail, USD_CUR)
        if prices:
            prices = sorted(prices, key=lambda x: x[0])
            last_prices = prices[0]
            coins_data[tail].local_timestamp = last_prices[0]
            coins_data[tail].current_price_currency = last_prices[2]
            coins_data[tail].historic_price_currency = {
                timestamp: price for timestamp, _, price, _ in prices}

        # load chia prices
        tail = XCH_FAKETAIL
        prices = WDB.retrive_price_tail_currency(conn, tail, USD_CUR)
        if prices:
            prices = sorted(prices, key=lambda x: x[0])
            last_prices = prices[0]
            coins_data[tail].local_timestamp = last_prices[0]
            coins_data[tail].current_price_currency = last_prices[2]
            coins_data[tail].historic_price_currency = {
                timestamp: price for timestamp, _, price, _ in prices}

            timestamp_price_chia = last_prices[0]
            current_price_chia = last_prices[2]
            historic_timestamp_chia = list(coins_data[tail].historic_price_currency.keys())
            historic_price_chia = list(coins_data[tail].historic_price_currency.values())


        # laod CAT price data
        fifteen_minutes = 15 * 60  # CONST for limit price convertion from XCH to currency
        for tail in coins_data:
            if tail == XCH_FAKETAIL or BTC_FAKETAIL:
                continue

            # retrive CAT price in XCH
            prices = WDB.retrive_price_tail_currency(conn, tail, XCH_CUR)
            if not prices:
                continue
            prices = sorted(prices, key=lambda x: x[0])
            last_prices = prices[0]
            coins_data[tail].local_timestamp = last_prices[0]
            coins_data[tail].current_price = last_prices[2]
            #coins_data[tail].historic_price = {}
            #for p in prices:
            #    coins_data[tail].historic_price[p[0]] = p[2]
            coins_data[tail].historic_price = {
                timestamp: price for timestamp, _, price, _ in prices}

            # here i should use the convert_historic_price_to_currency function
            if abs(timestamp_price_chia - coins_data[tail].local_timestamp) > fifteen_minutes:
                coins_data[tail].current_price_currency = coins_data[tail].current_price * current_price_chia
                coins_data[tail].current_price_date = timestamp_price_chia

            historic_timestamp = list(coins_data[tail].historic_price.keys())
            historic_price = list(coins_data[tail].historic_price.values())
            historic_price_currency = convert_historic_price_to_currency(
                historic_timestamp_chia, historic_price_chia,
                historic_timestamp, historic_price)
            coins_data[tail].historic_price_currency = historic_price_currency
            #coins_data[tail].historic_price_currency = dict(zip(historic_timestamp,
            #                                                    historic_price_currency))
            begin = historic_timestamp[0]
            end = historic_timestamp[-1]
            coins_data[tail].historic_range_price_data = (begin, end)


def get_spendable_coin(wallet_id):
    """Get spendable coins by waiting for the wallet to be ready"""
    coins = False
    count = 0
    #while not coins or count == 10:
    while not coins:
        coins = asyncio.run(
            call_rpc_wallet('get_spendable_coins', wallet_id=wallet_id))
        logging(debug_logger, "DEBUG", f"Coin retrive form: {coins}")
        if not coins:
            # temp workaround about not synced wallet
            time.sleep(5)
            count += 1
            continue
        else:
            return coins["confirmed_records"]
    return False


def fetch_cat_assets():
    """The CAT names for the wallet tables (asset_name, they point to it): from CATNAME, the
    only place that asks the name sources (asked again after CATNAME.REFRESH_AFTER)"""
    CATNAME.refresh()
    conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
    try:
        for asset_id, c in CATNAME.load_cat_names().items():
            WDB.insert_asset(conn, asset_id, c['name'], c['ticker'])
        WDB.insert_table_timestamp(conn, 'asset_name')
    finally:
        conn.close()


# wallet fetcher
# TODO: finger_list: List[int] is rendundant of fingers_state, List[FingerState]
def fetch_wallet(data_lock, fingers_state, fingers_list, finger_active,
                 coins_data, count_server):
    """Fetch wallet data."""

    logging(debug_logger, "DEBUG", "wallet fetcher started.")

    while True:

        count_server[0] += 1
        logging(debug_logger, "DEBUG", f'wallet fetcher loop counting: {count_server[0]}')

        original_logged_finger = asyncio.run(RPC.call_rpc_wallet('get_logged_in_fingerprint'))['fingerprint']
        finger_active[0] = original_logged_finger

        fingerprints = []
        ######################### LOAD CAT DATA #####################
        cat_data = threading.Thread(target=fetch_cat_assets, daemon=True)
        cat_data.start()

        ######################### FINGERPRINTS LOADING ################
        try:
            logging(debug_logger, "DEBUG", f'loading fingerprints.\n\n')
            fingerprints = asyncio.run(RPC.call_rpc_wallet('get_public_keys'))
            logging(debug_logger, "DEBUG", f'fingerprints: {fingerprints}')

            if fingerprints["success"]:
                fingerprints = fingerprints["public_key_fingerprints"]
            else:
                raise ConnectionError("The rpc call failed.")

            # get logged finger -> to place on a screen variable
            #screenState.active_pk = (False, asyncio.run(call_rpc_wallet('get_logged_in_fingerprint')))
            conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
            for finger in fingerprints:
                if finger in fingers_list:
                    continue
                else:
                    new_pk = TYPES.PkState()
                    new_pk.fingerprint = finger
                    key = RPC.call_rpc_daemon("get_key", fingerprint=finger)
                    new_pk.pk = key["public_key"]
                    new_pk.label = key["label"]
                    fingers_list.append(finger)
                    fingers_state.append(new_pk)

                    # store the fingerprints
                    logging(debug_logger, "DEBUG", 'WDB insert PK starting')

                    try:
                        pk_state_id = WDB.insert_pk(conn, finger, key["label"], key["public_key"])
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f'WDB insert_pk error: {e}')

                    if pk_state_id:
                        add_addresses_thread = threading.Thread(target=fetch_addresses,
                                                                args=(data_lock,
                                                                      finger,
                                                                      pk_state_id),
                                                                daemon=True)
                        add_addresses_thread.start()

                    logging(debug_logger, "DEBUG", 'WDB insert PK ended')

            logging(debug_logger, "DEBUG", 'fingerprint loading ended')
            conn.close()

        except Exception as e:
            logging(debug_logger, "DEBUG", "probably there is no chia node and wallet running")
            logging(debug_logger, "DEBUG", f"Exception: {e}")


        #################### LOAD WALLET ########################
        try:
            logging(debug_logger, "DEBUG", 'loading wallet.\n\n')

            conn = sqlite3.connect(DB_WDB, timeout=SQL_TIMEOUT)
            for finger in fingerprints:

                pk_state_id = WDB.retrive_pk(conn, finger)[0]
                logging(debug_logger, "DEBUG", f"SQL {pk_state_id}")
                logged_finger = asyncio.run(RPC.call_rpc_wallet('get_logged_in_fingerprint'))
                if logged_finger != finger:
                    result = asyncio.run(RPC.call_rpc_wallet('log_in', fingerprint=finger))

                #time.sleep(15)

                logging(debug_logger, "DEBUG", f"finger {finger}")
                logging(debug_logger, "DEBUG", f"finger list {fingers_list}")
                idx = fingers_list.index(finger)
                wallets = fingers_state[idx].wallets

                # chia wallet
                chia_wallet: TYPES.WalletState = TYPES.WalletState()
                chia_wallet_id = 1
                response = asyncio.run(RPC.call_rpc_wallet('get_wallet_balance', wallet_id=chia_wallet_id))
                logging(debug_logger, "DEBUG", f"rpc balance {response}")

                if response:
                    response = response["wallet_balance"]
                else:
                    raise ConnectionError("The rpc call failed.")
                    logging(debug_logger, "DEBUG", f'get balance did not get anything for the chia wallet. Finger; {finger}')
                chia_wallet.confirmed_wallet_balance = response['confirmed_wallet_balance'] / XCH_MOJO
                chia_wallet.spendable_balance = response['spendable_balance'] / XCH_MOJO
                chia_wallet.unspent_coin_count = response['unspent_coin_count']
                chia_wallet.name = "Chia"
                chia_wallet.ticker = "XCH"
                WDB.insert_wallet(conn, pk_state_id, XCH_FAKETAIL, chia_wallet)
                btc_data_thread = threading.Thread(target=fetch_btc_data,
                                                   args=(data_lock,
                                                         coins_data),
                                                   daemon=True)
                btc_data_thread.start()
                chia_data_thread = threading.Thread(target=fetch_chia_data,
                                                    args=(data_lock,
                                                          coins_data),
                                                    daemon=True)
                chia_data_thread.start()

                coins = get_spendable_coin(chia_wallet_id)
                #if coins:
                #    if len(coins) > 4:
                #        chia_wallet.coins.extend(coins[:4])
                #    else:
                #        chia_wallet.coins.extend(coins)
                chia_wallet.coins.extend(coins)
                wallets[XCH_FAKETAIL] = chia_wallet

                # add CATs
                cat_chia_wallets = asyncio.run(
                    RPC.call_rpc_wallet('get_wallets', type=6))["wallets"]

                logging(debug_logger, "DEBUG", f"chia cat wallet {cat_chia_wallets}")
                for e, i in enumerate(cat_chia_wallets):
                    cat_wallet = TYPES.WalletState()
                    balance = None
                    coins = []
                    try:
                        balance = asyncio.run(
                            RPC.call_rpc_wallet('get_wallet_balance', wallet_id=i['id']))["wallet_balance"]
                        logging(debug_logger, "DEBUG", f"rpc balance for a cat {balance}")
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"Balance error. Exception: {e}")
                        logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")
                        UTILS.logging_traceback("SERVICES fetch_wallet")

                    coins = get_spendable_coin(i['id'])
                    if coins:
                        cat_wallet.coins.extend(coins)
                    else:
                        logging(debug_logger, "DEBUG", f"Error while retriving spendable coins for {i['id']} asset and for the finger")

                    try:
                        transactions = asyncio.run(RPC.call_rpc_wallet('get_transactions',
                                                                   wallet_id=i['id']))["transactions"]
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"Coin retrive error for get_transaction. Probably wallet not synced? Exception: {e}")
                        logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")
                        logging(debug_logger, "DEBUG", f"Error for the {i['id']} asset and for the finger {finger}")
                        UTILS.logging_traceback("SERVICES fetch_wallet")
                    transactions_roto = []
                    for t in transactions:
                        transactions_roto.append(TYPES.TransactionRecordRoto(
                                                 t["confirmed_at_height"],
                                                 t["created_at_time"],
                                                 t["to_puzzle_hash"],
                                                 t["amount"],
                                                 t["fee_amount"],
                                                 t["confirmed"],
                                                 t["trade_id"],
                                                 t["type"],
                                                 t["name"])
                                                 )

                    try:
                        cat_wallet.transactions = transactions_roto
                    except Exception as e:
                        logging(debug_logger, "DEBUG", f"Exception: {e}")
                        logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")
                        UTILS.logging_traceback("SERVICES fetch_wallet")

                    tail = balance['asset_id']  # it is the tail...
                    cat_wallet.data = tail
                    #print(f'cata wallet data: ', cat_wallet.data)
                    # the names from CATNAME, the only place that asks the name sources
                    known = CATNAME.cat_name(cat_wallet.data)
                    cat_name_sym = {'name': known['name'] if known else 'unknown CAT',
                                    'symbol': known['ticker'] if known else None}
                    # fetch prices from dexi
                    WDB.insert_asset(conn, cat_wallet.data,
                                     cat_name_sym['name'],
                                     cat_name_sym['symbol'])
                    coin_data_thread = threading.Thread(target=fetch_coin_data,
                                                        args=(data_lock,
                                                              coins_data,
                                                              cat_wallet.data),
                                                        daemon=True)
                    coin_data_thread.start()

                    cat_wallet.name = cat_name_sym['name']
                    cat_wallet.ticker = cat_name_sym['symbol']
                    cat_wallet.confirmed_wallet_balance = balance['confirmed_wallet_balance'] // CAT_MOJO
                    cat_wallet.spendable_balance = balance['spendable_balance'] // CAT_MOJO
                    cat_wallet.unspent_coin_count = balance['unspent_coin_count']
                    # bedore i was using the wallet id of the cat wallet.
                    # now i am using the cat tail
                    #wallets[i['id']] = cat_wallet
                    wallets[cat_wallet.data] = cat_wallet
                    # evaluate if it is better to use the byte32 name

                    # store
                    WDB.insert_wallet(conn, pk_state_id, tail, cat_wallet)

                # add fake coins for testing
                #cat_test = {
                #    "a628c1c2c6fcb74d53746157e438e108eab5c0bb3e5c80ff9b1910b3e4832913":
                #    ("SBX", "Spacebucks"),
                #    "db1a9020d48d9d4ad22631b66ab4b9ebd3637ef7758ad38881348c5d24c38f20":
                #    ("DBX", "dexie bucks"),
                #    "e0005928763a7253a9c443d76837bdfab312382fc47cab85dad00be23ae4e82f":
                #    ("MBX", "Moonbucks"),
                #    "b8edcc6a7cf3738a3806fdbadb1bbcfc2540ec37f6732ab3a6a4bbcd2dbec105":
                #    ("MZ", "Monkeyzoo Token"),
                #    "e816ee18ce2337c4128449bc539fbbe2ecfdd2098c4e7cab4667e223c3bdc23d":
                #    ("HOA", "HOA COIN"),
                #    "ccda69ff6c44d687994efdbee30689be51d2347f739287ab4bb7b52344f8bf1d":
                #    ("BEPE", "BEPE"),
                #    "8ebf855de6eb146db5602f0456d2f0cbe750d57f821b6f91a8592ee9f1d4cf31":
                #    ("MRMT", "Marmot Coin"),
                #    "fa4a180ac326e67ea289b869e3448256f6af05721f7cf934cb9901baa6b7a99d":
                #    ("wUSDC.b", "Base warp.green USDC"),
                #    "e233f9c0ebc092f083aaacf6295402ed0a0bb1f9acb1b56500d8a4f5a5e4c957":
                #    ("MWIF", "MWIF"),
                #    "d1adf97f603cdec4998a63eb8ffdd19480a60e20751c8ec8386283b1d86bf3f9":
                #    ("MOG", "MOG"),
                #    "4cb15a8ecc85068fb1f98c09a5e489d1ad61b2af79690ce00f9fc4803c8b597f":
                #    ("wmilliETH", "Ethereum warp.green milliETH"),
                #    "70010d83542594dd44314efbae75d82b3d9ae7d946921ed981a6cd08f0549e50":
                #    ("LOVE", "LOVE"),
                #    "a66ce97b58a748b3bb2a8224713620cca0ca00cb87e75837b1f04e3a543aaa40":
                #    ("BANANA", "BANANA"),
                #    "ec9d874e152e888231024c72e391fc484e8b6a1cf744430a322a0544e207bf46":
                #    ("PEPE", "PepeCoin"),
                #    "ea830317f831a23b178aa653e50484568d30d2c5b34d8140e71247ead05961c7":
                #    ("CC", "Caesar Coin"),
                #    "b0495abe70851d43d8444f785daa4fb2aaa8dae6312d596ee318d2b5834cc987":
                #    ("DBW", "DBW"),
                #    "509deafe3cd8bbfbb9ccce1d930e3d7b57b40c964fa33379b18d628175eb7a8f":
                #    ("CH21", "Chia Holiday 2021")
                #    }

                #for e, cat_tail in enumerate(cat_test):
                #    if cat_tail in wallets:
                #        continue
                #    cat_wallet = TYPES.WalletState()
                #    balance = 999
                #    cat_wallet.data = cat_tail
                #    dexi_name = DEX.fetchDexiNameFromTail(cat_wallet.data)
                #    cat_wallet.name = dexi_name['name']
                #    cat_wallet.ticker = dexi_name['symbol']
                #    cat_wallet.confirmed_wallet_balance = 111
                #    cat_wallet.spendable_balance = 222
                #    cat_wallet.unspent_coin_count = 333
                #    wallets[cat_tail] = cat_wallet
                #    # fetch prices from dexi
                #    coin_data_thread = threading.Thread(target=fetch_coin_data,
                #                                        args=(data_lock,
                #                                              coins_data,
                #                                              cat_wallet.data),
                #                                        daemon=True)
                #    coin_data_thread.start()
                #    # evaluate if it is better to use the byte32 name

            conn.close()

            logging(debug_logger, "DEBUG", "loading wallet ended")

        except Exception as e:
            logging(debug_logger, "DEBUG", "probably there is no chia node and wallet running")
            logging(debug_logger, "DEBUG", f"Exception: {e}")
            UTILS.logging_traceback("SERVICES fetch_wallet")
            logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")

        try:
            result = asyncio.run(
                RPC.call_rpc_wallet('log_in', fingerprint=original_logged_finger))
            logging(debug_logger, "DEBUG", f"original fingerprint: {original_logged_finger}")
            logging(debug_logger, "DEBUG", f"call output log in: {result}")
            if not result:
                result = result['fingerprint']
            else:
                pass
        except Exception as e:
            logging(debug_logger, "DEBUG", "logging back to the main fingerprint")
            logging(debug_logger, "DEBUG", f"Exception: {e}")
            UTILS.logging_traceback("SERVICES fetch_wallet")
            logging(debug_logger, "DEBUG", f"Traceback: {traceback.format_exc()}")

        logging(debug_logger, "DEBUG", "begin sleep")
        time.sleep(10)
        logging(debug_logger, "DEBUG", "end sleep")
