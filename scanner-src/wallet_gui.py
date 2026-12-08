#!/usr/bin/env python3
"""Small desktop front end for the existing wallet scanner."""
import argparse
import builtins
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPlainTextEdit, QMessageBox, QProgressBar, QPushButton,
                               QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout, QWidget, QGraphicsDropShadowEffect)

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv-gui/bin/python"
RESULT_CACHE = Path.home() / ".local/state/wallet-scanner/results.json"
RESULT_MAX_AGE = 7 * 86400


def is_dark():
    if shutil.which("gsettings"):
        result = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                capture_output=True, text=True, timeout=2)
        if "prefer-dark" in result.stdout:
            return True
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply_theme(app):
    dark = is_dark()
    bg, card, text, muted, line, log = (("#151820", "rgba(45, 49, 61, 225)", "#f7f8fc", "#adb5c4", "rgba(255, 255, 255, 36)", "rgba(17, 20, 28, 145)") if dark
                                       else ("#e9eff8", "rgba(255, 255, 255, 230)", "#1d2532", "#687386", "rgba(55, 75, 105, 35)", "rgba(243, 247, 253, 210)"))
    blue = "#0a84ff" if dark else "#007aff"
    app.setStyleSheet(f"""
        QWidget#root {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {"#1c2737" if dark else "#dceafa"},stop:0.55 {bg},stop:1 {"#222030" if dark else "#f7f3fb"}); color: {text}; }}
        QFrame#card {{ background: {card}; border: 1px solid {line}; border-radius: 24px; }}
        QFrame#savedBanner {{ background: {"rgba(33, 100, 177, 55)" if dark else "rgba(230, 243, 255, 230)"}; border: 1px solid {"rgba(110, 176, 255, 95)" if dark else "rgba(75, 145, 225, 80)"}; border-radius: 15px; }}
        QDialog#passwordDialog {{ background: {bg}; color: {text}; }}
        QLineEdit {{ background: {log}; color: {text}; border: 1px solid {line}; border-radius: 11px; padding: 11px; }}
        QLineEdit:focus {{ border-color: {blue}; }}
        QCheckBox {{ color: {text}; spacing: 8px; padding: 5px; }}
        QCheckBox::indicator {{ width: 19px; height: 19px; }}
        QCheckBox::indicator:checked {{ image: url({ROOT / 'wallet-check-on.svg'}); }}
        QCheckBox::indicator:unchecked {{ image: url({ROOT / 'wallet-check-off.svg'}); }}
        QTabWidget::pane {{ border: 0; }}
        QTabBar::tab {{ color: {muted}; background: transparent; padding: 10px 17px; margin-right: 5px; border-radius: 10px; }}
        QTabBar::tab:selected {{ color: {text}; background: {"rgba(255, 255, 255, 31)" if dark else "rgba(255, 255, 255, 215)"}; }}
        QTabBar::tab:hover {{ color: {text}; }}
        QLabel {{ color: {text}; background: transparent; border: none; }}
        QLabel#muted {{ color: {muted}; }}
        QPushButton {{ background: {"rgba(255, 255, 255, 22)" if dark else "rgba(255, 255, 255, 190)"}; color: {text}; border: 1px solid {line}; border-radius: 11px; padding: 11px 18px; }}
        QPushButton:hover {{ background: {"rgba(255, 255, 255, 42)" if dark else "#ffffff"}; }}
        QPushButton#primary {{ background: {blue}; color: white; border: 0; border-radius: 11px; padding: 12px 18px; font-weight: 600; }}
        QPushButton#primary:hover {{ background: {"#409cff" if dark else "#0068d9"}; }}
        QPushButton#primary:disabled {{ background: {line}; color: {muted}; }}
        QPlainTextEdit {{ background: {log}; color: {text}; border: 1px solid {line}; border-radius: 12px; padding: 10px; }}
        QTableWidget {{ background: {log}; alternate-background-color: {"rgba(255, 255, 255, 9)" if dark else "rgba(255, 255, 255, 150)"}; color: {text}; border: 1px solid {line}; border-radius: 13px; gridline-color: {line}; selection-background-color: {blue}; }}
        QHeaderView::section {{ background: {card}; color: {muted}; border: 0; border-bottom: 1px solid {line}; padding: 8px; }}
        QProgressBar {{ background: {log}; border: 0; border-radius: 3px; height: 5px; }}
        QProgressBar::chunk {{ background: {blue}; border-radius: 3px; }}
    """)


class Console:
    def __init__(self, signal, cancelled=None):
        self.signal = signal
        self.cancelled = cancelled

    def write(self, value):
        if self.cancelled and self.cancelled.is_set():
            raise RuntimeError("Scan stopped by user")
        if value:
            self.signal.emit(value)
        return len(value)

    def flush(self):
        pass


class ScanWorker(QThread):
    output = Signal(str)
    question = Signal(str, bool)
    prices_ready = Signal(object)
    finished_scan = Signal(str)

    def __init__(self, browsers, wallets):
        super().__init__()
        self.browsers, self.wallets = browsers, wallets
        self.answer = None
        self.ready = threading.Event()
        self.cancelled = threading.Event()

    def prompt(self, label, secret=False):
        if self.cancelled.is_set():
            raise RuntimeError("Scan stopped by user")
        self.ready.clear()
        self.question.emit(label.strip().rstrip(":"), secret)
        self.ready.wait()
        if self.answer is None:
            raise RuntimeError("Scan cancelled at password prompt")
        return self.answer

    def respond(self, value):
        self.answer = value
        self.ready.set()

    def cancel(self):
        self.cancelled.set()
        self.respond(None)

    def run(self):
        from scan_all_wallets import main
        from check_runtime import missing
        old_input, old_getpass = builtins.input, getpass.getpass
        old_stdout, old_stderr = sys.stdout, sys.stderr
        try:
            absent = missing(ROOT)
            if absent:
                raise RuntimeError("Setup incomplete: " + ", ".join(absent) + ". Run the installer again")
            builtins.input = lambda label="": self.prompt(label)
            getpass.getpass = lambda prompt="Password: ", stream=None: self.prompt(prompt, True)
            sys.stdout = sys.stderr = Console(self.output, self.cancelled)
            args = ["--tokens", "--no-add-password"]
            if set(self.browsers) != {"chrome", "brave", "chromium"}:
                args += ["--browsers", ",".join(self.browsers)]
            if set(self.wallets) != {"Phantom", "MetaMask", "Backpack", "Solflare", "Rabby", "Doge Labs", "Plug", "TON", "Uniswap", "DPal", "Exodus"}:
                args += ["--wallets", ",".join(self.wallets)]
            main(args)
            from capital_prices import get_prices
            self.prices_ready.emit(get_prices())
            result = "Scan finished"
        except BaseException as exc:
            result = f"Scan stopped: {exc or type(exc).__name__}"
        finally:
            builtins.input, getpass.getpass = old_input, old_getpass
            sys.stdout, sys.stderr = old_stdout, old_stderr
        self.finished_scan.emit(result)


class SetupWorker(QThread):
    status = Signal(str)
    done = Signal(str)

    def run(self):
        try:
            self.status.emit("Installing wallet libraries…")
            subprocess.run([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                            "PyNaCl>=1.5,<2", "cryptography>=44,<48", "bip-utils==2.14.1", "solders>=0.26,<1"], check=True,
                           stdout=subprocess.DEVNULL)
            needs_reader = not (ROOT / "vault-reader").is_file()
            missing_tools = [name for name in ("gpg", "node") if not shutil.which(name)]
            if needs_reader and not shutil.which("go"):
                missing_tools.append("go")
            if missing_tools:
                self.status.emit("Installing system tools…")
                packages = [{"gpg": "gnupg", "go": "golang-go", "node": "nodejs"}[name] for name in missing_tools]
                subprocess.run(["pkexec", "apt-get", "install", "-y", *packages], check=True)
            if needs_reader:
                self.status.emit("Building the wallet reader…")
                subprocess.run(["go", "build", "-o", "vault-reader", "inspect.go"], cwd=ROOT, check=True,
                               stdout=subprocess.DEVNULL)
            self.status.emit("Checking the complete scan…")
            from check_runtime import missing
            absent = missing(ROOT)
            if absent:
                raise RuntimeError("Missing scan requirements: " + ", ".join(absent))
            self.status.emit("Creating the desktop shortcut…")
            entry = "\n".join(["[Desktop Entry]", "Type=Application", "Name=Wallet Scanner",
                               "Comment=Encrypted browser wallet backup and balance scan",
                               f"Exec={ROOT / 'run_wallet_scanner.sh'}", f"Icon={ROOT / 'wallet-scanner.svg'}",
                               "Terminal=false", "StartupWMClass=wallet-scanner", "Categories=Utility;Security;", "StartupNotify=true", ""])
            applications = Path.home() / ".local/share/applications"
            applications.mkdir(parents=True, exist_ok=True)
            (applications / "wallet-scanner.desktop").write_text(entry)
            desktop = Path.home() / "Desktop"
            if desktop.is_dir():
                shortcut = desktop / "Wallet Scanner.desktop"
                shortcut.write_text(entry)
                shortcut.chmod(0o755)
                if shutil.which("gio"):
                    subprocess.run(["gio", "set", str(shortcut), "metadata::trusted", "true"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.done.emit("Ready to scan")
        except Exception as exc:
            self.done.emit(f"Setup stopped: {exc}")


class Window(QWidget):
    def __init__(self, setup=False):
        super().__init__()
        self.setup = setup
        self.worker = None
        self.session_passwords = {}
        self.close_when_finished = False
        self.output_line = ""
        self.result_keys = set()
        from capital_prices import read_prices
        self.prices = read_prices()
        self.setObjectName("root")
        self.setWindowTitle("Wallet Scanner Setup" if setup else "Wallet Scanner")
        self.setMinimumSize(760, 660 if not setup else 430)
        self.resize(940 if not setup else 760, 700 if not setup else 460)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        card = QFrame()
        card.setObjectName("card")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 11)
        shadow.setColor(QColor(0, 0, 0, 45))
        card.setGraphicsEffect(shadow)
        body = QVBoxLayout(card)
        body.setContentsMargins(30, 28, 30, 28)
        body.setSpacing(13)
        title = QLabel("Wallet Scanner")
        font = QFont(self.font())
        font.setPointSize(font.pointSize() + 8)
        font.setWeight(QFont.Weight.DemiBold)
        title.setFont(font)
        body.addWidget(title)
        subtitle = QLabel("Set up secure local scanning." if setup else "Back up browser wallets and check balances.")
        subtitle.setObjectName("muted")
        body.addWidget(subtitle)
        if not setup:
            self.saved_banner = QFrame()
            self.saved_banner.setObjectName("savedBanner")
            saved_row = QHBoxLayout(self.saved_banner)
            saved_row.setContentsMargins(16, 10, 12, 10)
            self.saved_label = QLabel("Saved results are ready")
            saved_row.addWidget(self.saved_label, 1)
            self.saved_button = QPushButton("View saved results")
            self.saved_button.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
            saved_row.addWidget(self.saved_button)
            self.saved_banner.hide()
            body.addWidget(self.saved_banner)
        self.status = QLabel("Ready to install" if setup else "Choose what to scan")
        self.status.setObjectName("muted")
        body.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        body.addWidget(self.progress)
        self.tabs = QTabWidget() if not setup else None
        if self.tabs:
            overview = QWidget()
            overview_layout = QVBoxLayout(overview)
            overview_layout.setContentsMargins(0, 12, 0, 0)
            self.browser_boxes = self.add_choices(overview_layout, "Browsers", ("Chrome", "Brave", "Chromium"), "All browsers")
            self.wallet_boxes = self.add_choices(overview_layout, "Wallets", ("Phantom", "MetaMask", "Backpack", "Solflare", "Rabby", "Doge Labs", "Plug", "TON", "Uniswap", "DPal", "Exodus"), "All wallets")
            overview_layout.addStretch()
            self.tabs.addTab(overview, "Scan")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(800)
        self.log.setPlaceholderText("Setup messages appear here." if setup else "Scan progress appears here.")
        if self.tabs:
            results = QWidget()
            results_layout = QVBoxLayout(results)
            results_layout.setContentsMargins(0, 12, 0, 0)
            self.result_summary = QLabel("No scan results yet")
            self.result_summary.setObjectName("muted")
            results_layout.addWidget(self.result_summary)
            self.result_table = QTableWidget(0, 4)
            self.result_table.setHorizontalHeaderLabels(["Network", "Asset", "Balance", "Address"])
            for column in range(3):
                self.result_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.result_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.result_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
            self.result_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
            self.result_table.setAlternatingRowColors(True)
            self.result_table.verticalHeader().hide()
            self.result_table.verticalHeader().setDefaultSectionSize(34)
            self.result_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.result_table.customContextMenuRequested.connect(self.show_result_menu)
            QShortcut(QKeySequence.StandardKey.Copy, self.result_table, activated=self.copy_results)
            results_layout.addWidget(self.result_table)
            self.tabs.addTab(results, "Results")
            capital = QWidget()
            capital_layout = QVBoxLayout(capital)
            capital_layout.setContentsMargins(0, 12, 0, 0)
            self.capital_summary = QLabel("Complete a scan to see valued balances")
            self.capital_summary.setObjectName("muted")
            capital_layout.addWidget(self.capital_summary)
            self.capital_table = QTableWidget(0, 5)
            self.capital_table.setHorizontalHeaderLabels(["USD", "Network", "Asset", "Balance", "Address"])
            for column in range(4):
                self.capital_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.capital_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
            self.capital_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.capital_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
            self.capital_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
            self.capital_table.setAlternatingRowColors(True)
            self.capital_table.verticalHeader().hide()
            self.capital_table.verticalHeader().setDefaultSectionSize(34)
            self.capital_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.capital_table.customContextMenuRequested.connect(lambda point: self.show_table_menu(self.capital_table, point))
            QShortcut(QKeySequence.StandardKey.Copy, self.capital_table, activated=lambda: self.copy_table(self.capital_table))
            capital_layout.addWidget(self.capital_table)
            self.tabs.addTab(capital, "Capital")
            self.tabs.addTab(self.log, "Console")
            body.addWidget(self.tabs, 1)
            self.load_results()
            if self.has_saved_results:
                self.tabs.setCurrentIndex(1)
                self.status.setText("Saved results ready")
        else:
            body.addWidget(self.log, 1)
        self.button = QPushButton("Install wallet tools" if setup else "Start scan")
        self.button.setObjectName("primary")
        self.button.clicked.connect(self.start)
        actions = QHBoxLayout()
        actions.addWidget(self.button, 1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        actions.addWidget(self.close_button)
        body.addLayout(actions)
        outer.addWidget(card)

    def add_choices(self, layout, title, names, all_label):
        heading = QLabel(title)
        heading.setFont(QFont(self.font().family(), self.font().pointSize(), QFont.Weight.DemiBold))
        layout.addWidget(heading)
        grid = QGridLayout()
        all_box = QCheckBox(all_label)
        all_box.setChecked(True)
        grid.addWidget(all_box, 0, 0)
        boxes = {}
        for index, name in enumerate(names):
            box = QCheckBox(name)
            box.setChecked(True)
            grid.addWidget(box, 1 + index // 3, index % 3)
            boxes[name] = box
        def set_all(state):
            for box in boxes.values():
                box.setChecked(state == 2)
        def sync_all():
            all_box.blockSignals(True)
            all_box.setChecked(all(box.isChecked() for box in boxes.values()))
            all_box.blockSignals(False)
            self.button.setEnabled(bool(self.selected(self.browser_boxes)) and bool(self.selected(self.wallet_boxes))) if hasattr(self, "button") else None
        all_box.stateChanged.connect(set_all)
        for box in boxes.values():
            box.toggled.connect(sync_all)
        layout.addLayout(grid)
        return boxes

    @staticmethod
    def selected(boxes):
        return [name for name, box in boxes.items() if box.isChecked()]

    def start(self):
        if self.setup and self.button.text() == "Open Wallet Scanner":
            subprocess.Popen([str(ROOT / "run_wallet_scanner.sh")])
            self.close()
            return
        self.button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        if self.setup:
            self.worker = SetupWorker()
            self.worker.status.connect(self.set_status)
            self.worker.done.connect(self.finish)
        else:
            self.saved_banner.hide()
            self.result_table.setRowCount(0)
            self.result_keys.clear()
            self.capital_table.setRowCount(0)
            self.capital_summary.setText("Scanning for capital…")
            self.output_line = ""
            self.result_summary.setText("Scanning for nonzero balances…")
            browsers = [name.lower() for name in self.selected(self.browser_boxes)]
            wallets = self.selected(self.wallet_boxes)
            if not browsers or not wallets:
                self.set_status("Choose at least one browser and wallet")
                self.button.setEnabled(True)
                self.progress.setRange(0, 1)
                return
            self.worker = ScanWorker(browsers, wallets)
            self.worker.output.connect(self.append_output)
            self.worker.question.connect(self.ask)
            self.worker.prices_ready.connect(self.set_prices)
            self.worker.finished_scan.connect(self.finish)
            self.set_status("Scanning…")
        self.worker.start()

    def ask(self, label, secret):
        if not secret and ("[Y/n]" in label or "[y/N]" in label):
            choice = QMessageBox.question(self, "Wallet Scanner", label.split("[")[0].strip(),
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            self.worker.respond("y" if choice == QMessageBox.StandardButton.Yes else "n")
            return
        password_kind = None
        if secret:
            lower = label.casefold()
            if "password-file encryption password" in lower:
                password_kind = "password_file"
            elif "export encryption password" in lower or lower.startswith("password for "):
                password_kind = "export"
        if password_kind in self.session_passwords:
            self.worker.respond(self.session_passwords[password_kind])
            return
        dialog = QDialog(self)
        dialog.setObjectName("passwordDialog")
        dialog.setWindowTitle("Wallet Scanner")
        dialog.setMinimumWidth(410)
        shell = QVBoxLayout(dialog)
        shell.setContentsMargins(22, 22, 22, 22)
        card = QFrame()
        card.setObjectName("card")
        content = QVBoxLayout(card)
        content.setContentsMargins(24, 24, 24, 24)
        content.setSpacing(14)
        title = QLabel("Enter password" if secret else "Your answer")
        title.setFont(QFont(self.font().family(), self.font().pointSize() + 4, QFont.Weight.DemiBold))
        content.addWidget(title)
        hint = QLabel(label)
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        content.addWidget(hint)
        entry = QLineEdit()
        if secret:
            entry.setEchoMode(QLineEdit.EchoMode.Password)
        entry.returnPressed.connect(dialog.accept)
        content.addWidget(entry)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(cancel)
        proceed = QPushButton("Continue")
        proceed.setObjectName("primary")
        proceed.clicked.connect(dialog.accept)
        buttons.addWidget(proceed)
        content.addLayout(buttons)
        shell.addWidget(card)
        entry.setFocus()
        answer = entry.text() if dialog.exec() else None
        if answer and password_kind:
            self.session_passwords[password_kind] = answer
        self.worker.respond(answer)

    def set_status(self, message):
        self.status.setText(message)
        self.append_output(message + "\n")

    def append_output(self, message):
        if self.tabs:
            self.output_line += message
            while "\n" in self.output_line:
                line, self.output_line = self.output_line.split("\n", 1)
                self.add_result_line(line.strip())
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(message)
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()

    def add_result_line(self, line):
        if not line.startswith("NONZERO "):
            return
        parts = line.split()
        if len(parts) < 4:
            return
        chain = parts[1]
        if chain.startswith("evm:"):
            network = "Ethereum" if chain == "evm:1" else chain
        elif chain.startswith("solana:"):
            network = "Solana"
        else:
            network = chain
        token_line = len(parts) >= 5 and parts[2] not in ("0x",) and not parts[2].startswith("0x") and not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", parts[2])
        asset, address, balance = (parts[2], parts[3], parts[4]) if token_line else (("ETH" if network == "Ethereum" else "SOL" if network == "Solana" else chain.upper()), parts[2], parts[3])
        if token_line and parts[-2:] == ["base", "units"]:
            balance += " base units"
        else:
            balance = self.plain_balance(balance)
        key = (network, asset, address)
        if key in self.result_keys:
            return
        self.result_keys.add(key)
        row = self.result_table.rowCount()
        self.result_table.insertRow(row)
        for column, value in enumerate((network, asset, balance, address)):
            self.result_table.setItem(row, column, QTableWidgetItem(value))
        self.result_summary.setText(f"{len(self.result_keys)} nonzero balance{'s' if len(self.result_keys) != 1 else ''} found")
        if self.prices:
            self.render_capital()

    def load_results(self):
        self.has_saved_results = False
        try:
            data = json.loads(RESULT_CACHE.read_text())
            saved_at = data["saved_at"]
            rows = data["rows"]
            if not isinstance(saved_at, (int, float)) or not 0 <= time.time() - saved_at < RESULT_MAX_AGE or not isinstance(rows, list):
                return
            self.result_table.setRowCount(0)
            self.result_keys.clear()
            for values in rows:
                if not isinstance(values, list) or len(values) != 4 or not all(isinstance(value, str) for value in values):
                    continue
                if not values[2].endswith(" base units"):
                    values[2] = self.plain_balance(values[2])
                key = (values[0], values[1], values[3])
                if key in self.result_keys:
                    continue
                self.result_keys.add(key)
                row = self.result_table.rowCount()
                self.result_table.insertRow(row)
                for column, value in enumerate(values):
                    self.result_table.setItem(row, column, QTableWidgetItem(value))
            self.result_summary.setText(f"Saved results: {len(self.result_keys)} nonzero balance{'s' if len(self.result_keys) != 1 else ''}")
            self.has_saved_results = True
            self.saved_label.setText(f"{len(self.result_keys)} saved nonzero balances")
            self.saved_banner.show()
            self.render_capital()
        except (OSError, ValueError, KeyError, TypeError):
            return

    @staticmethod
    def plain_balance(value):
        try:
            return format(Decimal(value), "f")
        except InvalidOperation:
            return value

    def save_results(self):
        rows = [[self.result_table.item(row, column).text() for column in range(4)] for row in range(self.result_table.rowCount())]
        RESULT_CACHE.parent.mkdir(parents=True, exist_ok=True)
        temp = RESULT_CACHE.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump({"saved_at": time.time(), "rows": rows}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, RESULT_CACHE)
        from mirror_public_cache import mirror
        mirror(RESULT_CACHE)

    def set_prices(self, prices):
        self.prices = prices
        self.render_capital()

    def render_capital(self):
        from capital_prices import PRICE_IDS
        self.capital_table.setRowCount(0)
        if not self.prices:
            self.capital_summary.setText("Prices unavailable; balances remain in Results")
            return
        valued = []
        unpriced = 0
        for row in range(self.result_table.rowCount()):
            network, asset, amount, address = (self.result_table.item(row, column).text() for column in range(4))
            coin = self.prices["coins"].get(PRICE_IDS.get((network, asset)))
            if not coin:
                unpriced += 1
                continue
            try:
                if amount.endswith(" base units"):
                    decimals = coin.get("decimals")
                    if not isinstance(decimals, int) or not 0 <= decimals <= 30:
                        unpriced += 1
                        continue
                    tokens = Decimal(amount.removesuffix(" base units")) / (Decimal(10) ** decimals)
                    amount = format(tokens, "f")
                else:
                    tokens = Decimal(amount)
                usd = tokens * Decimal(coin["price"])
            except (InvalidOperation, TypeError, ValueError):
                unpriced += 1
                continue
            if usd > Decimal("0.01"):
                valued.append((usd, network, asset, amount, address))
        valued.sort(key=lambda item: item[0], reverse=True)
        for usd, network, asset, amount, address in valued:
            row = self.capital_table.rowCount()
            self.capital_table.insertRow(row)
            for column, value in enumerate((f"${usd:,.2f}", network, asset, amount, address)):
                self.capital_table.setItem(row, column, QTableWidgetItem(value))
        date = datetime.fromtimestamp(self.prices["saved_at"]).strftime("%b %d")
        self.capital_summary.setText(f"{len(valued)} balances over $0.01 · USD prices from {date}" + (f" · {unpriced} without prices" if unpriced else ""))

    def copy_results(self):
        self.copy_table(self.result_table)

    def copy_table(self, table):
        indexes = table.selectedIndexes()
        if not indexes:
            item = table.currentItem()
            if item:
                QApplication.clipboard().setText(item.text())
            return
        rows = sorted({index.row() for index in indexes})
        columns = sorted({index.column() for index in indexes})
        selected = {(index.row(), index.column()) for index in indexes}
        text = "\n".join("\t".join(table.item(row, column).text() if (row, column) in selected and table.item(row, column) else "" for column in columns) for row in rows)
        QApplication.clipboard().setText(text)

    def show_result_menu(self, point):
        self.show_table_menu(self.result_table, point)

    def show_table_menu(self, table, point):
        item = table.itemAt(point)
        menu = QMenu(table)
        if item:
            menu.addAction("Copy cell", lambda: QApplication.clipboard().setText(item.text()))
        if table.selectedIndexes():
            menu.addAction("Copy selection", lambda: self.copy_table(table))
        if not menu.isEmpty():
            menu.exec(table.viewport().mapToGlobal(point))

    def finish(self, message):
        self.set_status(message)
        if self.tabs:
            if message == "Scan finished":
                try:
                    self.save_results()
                    self.has_saved_results = True
                    self.saved_label.setText(f"{len(self.result_keys)} saved nonzero balances")
                    self.saved_banner.show()
                except OSError as exc:
                    self.set_status(f"Could not save results: {exc}")
            else:
                self.load_results()
            if not self.result_keys:
                self.result_summary.setText("No nonzero balances found" if message == "Scan finished" else "Scan incomplete; see Console")
            self.tabs.setCurrentIndex(1)
        if message.startswith("Scan stopped"):
            self.session_passwords.clear()
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if message in ("Ready to scan", "Scan finished") else 0)
        self.progress.hide()
        self.button.setEnabled(self.setup or (bool(self.selected(self.browser_boxes)) and bool(self.selected(self.wallet_boxes))))
        if self.setup and message == "Ready to scan":
            self.button.setText("Open Wallet Scanner")
        if self.close_when_finished:
            self.close()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.close_when_finished = True
            self.status.setText("Stopping scan…")
            self.close_button.setEnabled(False)
            if isinstance(self.worker, ScanWorker):
                self.worker.cancel()
            event.ignore()
        else:
            self.session_passwords.clear()
            event.accept()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", action="store_true")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setDesktopFileName("wallet-scanner")
    app.setWindowIcon(QIcon(str(ROOT / "wallet-scanner.svg")))
    apply_theme(app)
    QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: apply_theme(app))
    window = Window(setup=args.setup)
    window.setWindowIcon(app.windowIcon())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
