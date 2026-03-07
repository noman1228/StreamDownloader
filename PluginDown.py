import os
import re
import sys
import json
import time
import shutil
import zipfile
import argparse
from pathlib import Path
from urllib.parse import urlparse

import requests
from playwright.sync_api import sync_playwright

# Qt
from PySide6.QtCore import Qt, QThread, Signal, QSettings
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QPushButton, QFileDialog, QCheckBox,
    QTextEdit, QProgressBar, QMessageBox, QGroupBox, QSizePolicy
)

# =========================
# Config / Constants
# =========================

MARKET_DOMAIN = "marketplace.elgato.com"
PURCHASE_LINK_URL = "https://marketplace.elgato.com/api/proxy/items/{item_id}/purchase-link"

APP_NAME = "StreamDeck to StreamDock Auto Installer"
ORG_NAME = "JMT"

DEFAULT_PROFILE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "ElgatoCookieProfile"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"
DEFAULT_PROTOCOL_SCHEME = "streamdeck"  # e.g. streamdeck://plugins/install/<uuid>

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


# =========================
# Helpers
# =========================

def is_uuid(s: str) -> bool:
    return bool(UUID_RE.match((s or "").strip()))


def extract_uuid_from_protocol_url(url: str) -> str | None:
    """
    Accepts:
      streamdeck://plugins/install/<uuid>
      streamdock://plugins/install/<uuid>
      streamdeck://plugins/install/<uuid>?whatever
    """
    try:
        u = urlparse(url)
        path = (u.path or "").strip("/")
        parts = path.split("/")
        # Expected: /install/<uuid>
        if len(parts) >= 2 and parts[0].lower() == "install":
            candidate = parts[1]
            if is_uuid(candidate):
                return candidate
        return None
    except Exception:
        return None


def safe_mkdir(p: Path):
    p.mkdir(parents=True, exist_ok=True)


def human_bytes(n: int) -> str:
    step = 1024.0
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < step:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= step
    return f"{n:.2f} PB"


def default_vsd_plugin_dir_guess() -> Path:
    """
    Best-effort guess. You can override in GUI.
    This is the Plugins ROOT (where plugin folders live).
    """
    roaming = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))

    candidates = [
        roaming / "HotSpot" / "StreamDock" / "plugins",
        roaming / "VSDinside" / "StreamDock" / "Plugins",
        roaming / "VSDStreamDock" / "Plugins",
        local / "VSDinside" / "VSDStreamDock" / "Plugins",
        local / "VSDStreamDock" / "Plugins",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


# =========================
# Playwright Cookie Grabber
# =========================

def get_marketplace_cookies(user_data_dir: Path, headless_preferred: bool, status_cb=None) -> dict:
    """
    Uses Chromium persistent context. Headless by default.
    If not logged in, falls back to headful for login once.
    """
    def set_status(msg: str):
        if status_cb:
            status_cb(msg)

    safe_mkdir(user_data_dir)

    with sync_playwright() as p:
        for attempt in range(2):
            headless = headless_preferred if attempt == 0 else False
            set_status(f"Launching Chromium ({'headless' if headless else 'headful'})…")

            context = p.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                headless=headless,
                args=[
                    "--disable-background-networking",
                    "--disable-background-timer-throttling",
                    "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding",
                ],
            )
            try:
                page = context.new_page()
                set_status("Opening marketplace…")
                page.goto(f"https://{MARKET_DOMAIN}/", wait_until="domcontentloaded", timeout=60000)

                cookies = context.cookies([f"https://{MARKET_DOMAIN}/"])
                cookie_map = {c["name"]: c["value"] for c in cookies}

                has_authish = any(
                    k.startswith("__Host-kc_at") or k.startswith("__Secure-kc_rt") or "next-auth" in k
                    for k in cookie_map.keys()
                )

                if has_authish:
                    set_status(f"Cookies acquired ({len(cookie_map)}).")
                    return cookie_map

                if headless:
                    set_status("Not logged in (no auth cookies). Falling back to headful for login…")
                    continue

                set_status("Please log in in the opened window. Waiting for auth cookies…")
                deadline = time.time() + 300
                while time.time() < deadline:
                    cookies = context.cookies([f"https://{MARKET_DOMAIN}/"])
                    cookie_map = {c["name"]: c["value"] for c in cookies}
                    has_authish = any(
                        k.startswith("__Host-kc_at") or k.startswith("__Secure-kc_rt") or "next-auth" in k
                        for k in cookie_map.keys()
                    )
                    if has_authish:
                        set_status(f"Login detected. Cookies acquired ({len(cookie_map)}).")
                        return cookie_map
                    time.sleep(1)

                raise RuntimeError("Login not detected within 5 minutes.")
            finally:
                try:
                    context.close()
                except Exception:
                    pass

    raise RuntimeError("Failed to acquire cookies from Chromium.")


# =========================
# Marketplace + Download + Install
# =========================

def fetch_purchase_link(cookies: dict, item_id: str, status_cb=None) -> dict:
    def set_status(msg: str):
        if status_cb:
            status_cb(msg)

    url = PURCHASE_LINK_URL.format(item_id=item_id)
    session = requests.Session()
    session.cookies.update(cookies)

    headers = {
        "Accept": "*/*",
        "Origin": "https://marketplace.elgato.com",
        "Referer": "https://marketplace.elgato.com/",
        "User-Agent": "Mozilla/5.0",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    set_status("Resolving purchase link…")
    r = session.get(url, headers=headers, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"purchase-link failed: HTTP {r.status_code} — {r.text[:500]}")
    data = r.json()

    if "direct_link" not in data:
        raise RuntimeError(f"Unexpected response (no direct_link): {json.dumps(data)[:1000]}")
    return data


def download_with_progress(url: str, out_path: Path, status_cb=None):
    def set_status(msg: str):
        if status_cb:
            status_cb(msg)

    safe_mkdir(out_path.parent)

    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", "0") or "0")
        got = 0
        last_ui = time.time()

        with open(out_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                f.write(chunk)
                got += len(chunk)

                now = time.time()
                if now - last_ui >= 0.1:
                    if total > 0:
                        pct = got / total * 100.0
                        set_status(f"Downloading… {pct:.1f}% ({human_bytes(got)} / {human_bytes(total)})")
                    else:
                        set_status(f"Downloading… {human_bytes(got)}")
                    last_ui = now

    set_status(f"Download complete: {out_path.name}")


def install_streamdeckplugin(plugin_file: Path, plugins_root: Path, status_cb=None):
    """
    Extract the .streamDeckPlugin archive directly into the Plugins root.
    The folder inside the zip becomes the plugin folder.
    """
    def set_status(msg: str):
        if status_cb:
            status_cb(msg)

    if not plugin_file.exists():
        raise FileNotFoundError(str(plugin_file))

    safe_mkdir(plugins_root)

    set_status("Extracting plugin into Plugins root…")

    with zipfile.ZipFile(plugin_file, "r") as z:
        names = z.namelist()
        top_levels = {n.split("/")[0] for n in names if "/" in n}

        if len(top_levels) == 1:
            folder_name = list(top_levels)[0]
            target_folder = plugins_root / folder_name
            if target_folder.exists():
                set_status("Replacing existing plugin folder…")
                shutil.rmtree(target_folder, ignore_errors=True)

        z.extractall(plugins_root)

    set_status("Plugin installed successfully.")
    return plugins_root


# =========================
# Windows Protocol Handler
# =========================

def register_protocol_handler(scheme: str, script_path: Path):
    """
    Registers URL protocol handler in HKCU:
      HKEY_CURRENT_USER\Software\Classes\<scheme>\shell\open\command
    Launches:
      - If running as exe: <exe_path> --protocol "%1"
      - If running as script: python "<script_path>" --protocol "%1"
    """
    if os.name != "nt":
        raise RuntimeError("Protocol handler registration is Windows-only.")

    import winreg

    # Detect if running as a PyInstaller exe
    is_exe = getattr(sys, 'frozen', False)
    
    if is_exe:
        # Running as bundled exe
        exe_path = Path(sys.executable).resolve()
        cmd = f"\"{exe_path}\" --protocol \"%1\""
    else:
        # Running as Python script
        python_exe = Path(sys.executable).resolve()
        script_path = script_path.resolve()
        cmd = f"\"{python_exe}\" \"{script_path}\" --protocol \"%1\""

    base = rf"Software\Classes\{scheme}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f"{scheme} URL")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
        winreg.SetValueEx(k, None, 0, winreg.REG_SZ, cmd)


def unregister_protocol_handler(scheme: str):
    if os.name != "nt":
        raise RuntimeError("Protocol handler removal is Windows-only.")

    import winreg

    def delete_tree(root, subkey):
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                while True:
                    try:
                        child = winreg.EnumKey(k, 0)
                        delete_tree(root, subkey + "\\" + child)
                    except OSError:
                        break
        except FileNotFoundError:
            return
        winreg.DeleteKey(root, subkey)

    delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{scheme}")


# =========================
# Protocol Invocation Install
# =========================

def run_protocol_install(protocol_url: str):
    """
    Called when Windows launches us via scheme://... handler.
    Uses persisted settings when available.
    """
    item_id = extract_uuid_from_protocol_url(protocol_url)
    if not item_id:
        raise RuntimeError(f"Could not parse UUID from URL: {protocol_url}")

    settings = QSettings(ORG_NAME, APP_NAME)
    prof = Path(settings.value("profile_dir", str(DEFAULT_PROFILE_DIR)))
    plugins_root = Path(settings.value("plugins_root", str(default_vsd_plugin_dir_guess())))
    dld = Path(settings.value("download_dir", str(DEFAULT_DOWNLOAD_DIR)))
    headless = settings.value("headless", True, type=bool)
    keep = settings.value("keep_download", True, type=bool)

    def log(msg: str):
        print(msg, flush=True)

    log(f"[protocol] URL: {protocol_url}")
    log(f"[protocol] UUID: {item_id}")
    log(f"[protocol] Profile: {prof}")
    log(f"[protocol] Plugins Root: {plugins_root}")
    log(f"[protocol] Download Dir: {dld}")
    log(f"[protocol] Headless: {headless}  Keep: {keep}")

    cookies = get_marketplace_cookies(prof, headless_preferred=headless, status_cb=log)
    data = fetch_purchase_link(cookies, item_id, status_cb=log)
    direct = data["direct_link"]

    out_file = dld / f"{item_id}.streamDeckPlugin"
    download_with_progress(direct, out_file, status_cb=log)

    install_streamdeckplugin(out_file, plugins_root, status_cb=log)

    if not keep:
        try:
            out_file.unlink(missing_ok=True)
            log("[protocol] Removed downloaded file (keep_download disabled).")
        except Exception:
            pass

    log("[protocol] DONE.")


# =========================
# Qt Worker
# =========================

class InstallWorker(QThread):
    status = Signal(str)
    progress = Signal(int)
    done = Signal(bool, str)

    def __init__(self, item_id: str, profile_dir: Path, plugins_root: Path, download_dir: Path, headless: bool, keep_download: bool):
        super().__init__()
        self.item_id = item_id
        self.profile_dir = profile_dir
        self.plugins_root = plugins_root
        self.download_dir = download_dir
        self.headless = headless
        self.keep_download = keep_download

    def run(self):
        try:
            self.status.emit("Starting…")
            self.progress.emit(2)

            cookies = get_marketplace_cookies(
                user_data_dir=self.profile_dir,
                headless_preferred=self.headless,
                status_cb=self.status.emit
            )

            self.progress.emit(15)

            data = fetch_purchase_link(cookies, self.item_id, status_cb=self.status.emit)
            direct = data["direct_link"]

            out_file = self.download_dir / f"{self.item_id}.streamDeckPlugin"
            self.progress.emit(25)

            def dl_status(msg: str):
                self.status.emit(msg)
                m = re.search(r"(\d+(\.\d+)?)%", msg)
                if m:
                    pct = float(m.group(1))
                    # map 25..80
                    mapped = int(25 + (pct * 0.55))
                    self.progress.emit(max(25, min(80, mapped)))

            download_with_progress(direct, out_file, status_cb=dl_status)
            self.progress.emit(85)

            install_streamdeckplugin(out_file, self.plugins_root, status_cb=self.status.emit)
            self.progress.emit(95)

            if not self.keep_download:
                try:
                    out_file.unlink(missing_ok=True)
                    self.status.emit("Removed downloaded file (keep_download disabled).")
                except Exception:
                    pass

            self.progress.emit(100)
            self.done.emit(True, "Installed successfully.")
        except Exception as e:
            self.progress.emit(0)
            self.done.emit(False, str(e))


# =========================
# Qt GUI
# =========================

class InstallerWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(980, 640)
        self.settings = QSettings(ORG_NAME, APP_NAME)

        self.worker = None

        self._build_ui()
        self._load_settings()
        self._apply_style()

    def _apply_style(self):
        # Modern dark-ish theme (no external deps)
        self.setStyleSheet("""
            QWidget {
                background: #14161a;
                color: #e7eaf0;
                font-size: 13px;
            }
            QGroupBox {
                border: 1px solid #2b2f36;
                border-radius: 10px;
                margin-top: 10px;
                padding: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
                color: #cdd6f4;
            }
            QLineEdit, QTextEdit {
                background: #1b1f26;
                border: 1px solid #2b2f36;
                border-radius: 8px;
                padding: 8px;
            }
            QPushButton {
                background: #232a35;
                border: 1px solid #2b2f36;
                border-radius: 10px;
                padding: 10px 12px;
            }
            QPushButton:hover { background: #2b3442; }
            QPushButton:pressed { background: #1e2530; }
            QPushButton:disabled { color: #6b7280; background: #1a1d22; border-color: #22262c; }

            QProgressBar {
                background: #1b1f26;
                border: 1px solid #2b2f36;
                border-radius: 10px;
                text-align: center;
                padding: 2px;
            }
            QProgressBar::chunk {
                background: #4f46e5;
                border-radius: 8px;
            }
        """)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("StreamDock Auto Installer")
        f = title.font()
        f.setPointSize(16)
        f.setBold(True)
        title.setFont(f)
        subtitle = QLabel("Elgato Marketplace → download → install into VSD plugins root")
        subtitle.setStyleSheet("color:#9aa4b2;")
        header_left = QVBoxLayout()
        header_left.addWidget(title)
        header_left.addWidget(subtitle)
        header.addLayout(header_left)
        header.addStretch(1)

        self.btn_install = QPushButton("Install")
        self.btn_install.clicked.connect(self.on_install_clicked)
        header.addWidget(self.btn_install)

        root.addLayout(header)

        # Main group
        g_main = QGroupBox("Install")
        gl = QGridLayout(g_main)
        gl.setColumnStretch(1, 1)

        gl.addWidget(QLabel("Plugin UUID"), 0, 0)
        self.ed_uuid = QLineEdit()
        self.ed_uuid.setPlaceholderText("xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx")
        gl.addWidget(self.ed_uuid, 0, 1)

        gl.addWidget(QLabel("Chromium Profile (persistent cookies)"), 1, 0)
        self.ed_profile = QLineEdit()
        gl.addWidget(self.ed_profile, 1, 1)
        b = QPushButton("Browse")
        b.clicked.connect(lambda: self.pick_dir(self.ed_profile))
        gl.addWidget(b, 1, 2)

        gl.addWidget(QLabel("Plugins Root Directory"), 2, 0)
        self.ed_plugins_root = QLineEdit()
        gl.addWidget(self.ed_plugins_root, 2, 1)
        b = QPushButton("Browse")
        b.clicked.connect(lambda: self.pick_dir(self.ed_plugins_root))
        gl.addWidget(b, 2, 2)

        gl.addWidget(QLabel("Download Directory"), 3, 0)
        self.ed_download = QLineEdit()
        gl.addWidget(self.ed_download, 3, 1)
        b = QPushButton("Browse")
        b.clicked.connect(lambda: self.pick_dir(self.ed_download))
        gl.addWidget(b, 3, 2)

        self.cb_headless = QCheckBox("Headless (auto; falls back to headful if login needed)")
        self.cb_keep = QCheckBox("Keep downloaded .streamDeckPlugin")
        self.cb_headless.setChecked(True)
        self.cb_keep.setChecked(True)

        opt_row = QHBoxLayout()
        opt_row.addWidget(self.cb_headless)
        opt_row.addWidget(self.cb_keep)
        opt_row.addStretch(1)
        gl.addLayout(opt_row, 4, 0, 1, 3)

        root.addWidget(g_main)

        # Protocol group
        g_proto = QGroupBox("Protocol Handler (Chrome click → auto-install)")
        pg = QGridLayout(g_proto)
        pg.setColumnStretch(1, 1)

        pg.addWidget(QLabel("Scheme"), 0, 0)
        self.ed_scheme = QLineEdit()
        self.ed_scheme.setMaximumWidth(220)
        pg.addWidget(self.ed_scheme, 0, 1)

        self.btn_register = QPushButton("Register Handler")
        self.btn_register.clicked.connect(self.on_register_clicked)
        self.btn_unregister = QPushButton("Unregister Handler")
        self.btn_unregister.clicked.connect(self.on_unregister_clicked)

        row = QHBoxLayout()
        row.addWidget(self.btn_register)
        row.addWidget(self.btn_unregister)
        row.addStretch(1)
        pg.addLayout(row, 0, 2)

        hint = QLabel("Intercepts URLs like:  scheme://plugins/install/<uuid>  (e.g., streamdeck://plugins/install/...)")
        hint.setStyleSheet("color:#9aa4b2;")
        pg.addWidget(hint, 1, 0, 1, 3)

        root.addWidget(g_proto)

        # Progress + log
        self.progress = QProgressBar()
        self.progress.setValue(0)
        root.addWidget(self.progress)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self.log)

    def pick_dir(self, target_lineedit: QLineEdit):
        start = target_lineedit.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "Select Folder", start)
        if path:
            target_lineedit.setText(path)

    def _log(self, msg: str):
        self.log.append(msg)

    def _set_busy(self, busy: bool):
        self.btn_install.setEnabled(not busy)
        self.btn_register.setEnabled(not busy)
        self.btn_unregister.setEnabled(not busy)
        self.ed_uuid.setEnabled(not busy)

    def _load_settings(self):
        self.ed_profile.setText(self.settings.value("profile_dir", str(DEFAULT_PROFILE_DIR)))
        self.ed_plugins_root.setText(self.settings.value("plugins_root", str(default_vsd_plugin_dir_guess())))
        self.ed_download.setText(self.settings.value("download_dir", str(DEFAULT_DOWNLOAD_DIR)))
        self.ed_scheme.setText(self.settings.value("protocol_scheme", DEFAULT_PROTOCOL_SCHEME))
        self.cb_headless.setChecked(self.settings.value("headless", True, type=bool))
        self.cb_keep.setChecked(self.settings.value("keep_download", True, type=bool))

    def _save_settings(self):
        self.settings.setValue("profile_dir", self.ed_profile.text().strip())
        self.settings.setValue("plugins_root", self.ed_plugins_root.text().strip())
        self.settings.setValue("download_dir", self.ed_download.text().strip())
        self.settings.setValue("protocol_scheme", self.ed_scheme.text().strip())
        self.settings.setValue("headless", self.cb_headless.isChecked())
        self.settings.setValue("keep_download", self.cb_keep.isChecked())

    def on_register_clicked(self):
        scheme = self.ed_scheme.text().strip()
        if not scheme:
            QMessageBox.critical(self, "Error", "Protocol scheme is empty.")
            return
        try:
            self._save_settings()
            register_protocol_handler(scheme, Path(__file__))
            self._log(f"Registered protocol handler: {scheme}://")
            QMessageBox.information(self, "Done", f"Registered handler for {scheme}://")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def on_unregister_clicked(self):
        scheme = self.ed_scheme.text().strip()
        if not scheme:
            QMessageBox.critical(self, "Error", "Protocol scheme is empty.")
            return
        try:
            unregister_protocol_handler(scheme)
            self._log(f"Unregistered protocol handler: {scheme}://")
            QMessageBox.information(self, "Done", f"Unregistered handler for {scheme}://")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def on_install_clicked(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "Busy", "An install is already running.")
            return

        item = self.ed_uuid.text().strip()
        if not is_uuid(item):
            QMessageBox.critical(self, "Error", "Enter a valid plugin UUID.")
            return

        profile_dir = Path(self.ed_profile.text().strip())
        plugins_root = Path(self.ed_plugins_root.text().strip())
        download_dir = Path(self.ed_download.text().strip())
        headless = self.cb_headless.isChecked()
        keep = self.cb_keep.isChecked()

        self._save_settings()
        self.progress.setValue(0)
        self._set_busy(True)
        self._log("Starting…")

        self.worker = InstallWorker(item, profile_dir, plugins_root, download_dir, headless, keep)
        self.worker.status.connect(self._log)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.done.connect(self.on_install_done)
        self.worker.start()

    def on_install_done(self, ok: bool, msg: str):
        self._set_busy(False)
        if ok:
            self._log("Done.")
            QMessageBox.information(self, "Installed", msg)
        else:
            self._log(f"FAILED: {msg}")
            QMessageBox.critical(self, "Error", msg)


# =========================
# Main
# =========================

def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--protocol", help='Protocol URL invocation (e.g., streamdeck://plugins/install/<uuid>)')
    ap.add_argument("--no-gui", action="store_true", help="Run without GUI (debug)")
    args = ap.parse_args()

    # Protocol invocation path (Chrome click)
    if args.protocol:
        # Needs QSettings; create minimal app context on Windows sometimes helps init
        # but QSettings works without QApplication; we’ll keep it simple.
        run_protocol_install(args.protocol)
        return

    if args.no_gui:
        print("No-GUI mode: nothing to do (use --protocol or run GUI).")
        return

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    w = InstallerWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()