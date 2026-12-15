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

try:
    from onewallet_version import VERSION as APP_VERSION
except ImportError:
    build_file = Path(__file__).resolve().parent.parent / "build-package.py"
    match = re.search(r'^VERSION = "([^"]+)"$', build_file.read_text(), re.M) if build_file.is_file() else None
    APP_VERSION = match.group(1) if match else "unknown"

from PySide6.QtCore import QThread, Qt, Signal, QTimer, QEvent
from functools import lru_cache
from PySide6.QtCore import QSize
from PySide6.QtGui import QPixmap, QColor, QFont, QGuiApplication, QIcon, QKeySequence, QShortcut, QTextCursor, QPen, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel as _QLabel,
                                QLineEdit, QPlainTextEdit, QMenu, QMessageBox as _QMessageBox, QProgressBar, QPushButton, QStackedWidget,
                                QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout, QWidget, QGraphicsDropShadowEffect,
                                QScrollArea, QSizeGrip, QStyledItemDelegate, QStyleOptionViewItem, QStyle)

class OutlineSelectionDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        normal = QStyleOptionViewItem(option)
        normal.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        super().paint(painter, normal, index)
        if selected:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("#0a84ff"), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(option.rect.adjusted(1, 1, -2, -2), 6, 6)
            painter.restore()

class QLabel(_QLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.setWordWrap(True)


class QMessageBox(_QMessageBox):
    @classmethod
    def _selectable(cls, icon, parent, title, message, buttons=None, default=None):
        box = cls(icon, title, message, buttons or cls.StandardButton.Ok, parent)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        if default is not None:
            box.setDefaultButton(default)
        return cls.StandardButton(box.exec())

    @classmethod
    def warning(cls, parent, title, message, buttons=None, default=None):
        return cls._selectable(cls.Icon.Warning, parent, title, message, buttons, default)

    @classmethod
    def information(cls, parent, title, message, buttons=None, default=None):
        return cls._selectable(cls.Icon.Information, parent, title, message, buttons, default)

    @classmethod
    def question(cls, parent, title, message, buttons=None, default=None):
        return cls._selectable(cls.Icon.Question, parent, title, message, buttons, default)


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
    glass = ("qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(58,64,80,242),stop:0.5 rgba(41,46,60,239),stop:1 rgba(35,40,54,244))" if dark
             else "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(255,255,255,243),stop:0.5 rgba(247,250,255,238),stop:1 rgba(236,243,252,244))")
    app.setStyleSheet(f"""
        QWidget#root {{ background: transparent; color: {text}; }}
        QFrame#card {{ background: {glass}; border: 1px solid {"rgba(255,255,255,66)" if dark else "rgba(255,255,255,245)"}; border-radius: 28px; }}
        QFrame#windowBar {{ background: transparent; border: none; }}
        QLabel#windowName {{ color: {muted}; font-size: 12px; font-weight: 600; }}
        QFrame#choicePanel {{ background: {"rgba(255,255,255,12)" if dark else "rgba(255,255,255,145)"}; border: 1px solid {line}; border-radius: 17px; }}
        QFrame#savedBanner {{ background: {"rgba(33, 100, 177, 55)" if dark else "rgba(230, 243, 255, 230)"}; border: 1px solid {"rgba(110, 176, 255, 95)" if dark else "rgba(75, 145, 225, 80)"}; border-radius: 15px; }}
        QFrame#issueBanner {{ background: {"rgba(160, 113, 55, 43)" if dark else "rgba(255, 247, 231, 236)"}; border: 1px solid {"rgba(226, 179, 112, 85)" if dark else "rgba(224, 181, 105, 100)"}; border-radius: 15px; }}
        QFrame#capitalTotalCard {{ background: {"rgba(49, 65, 63, 190)" if dark else "rgba(235, 255, 244, 210)"}; border: 1px solid rgba(98, 249, 155, 75); border-radius: 18px; }}
        QLabel#capitalTotalValue {{ color: #62F99B; font-size: 25px; font-weight: 400; }}
        QLabel#issueHeading {{ font-size: 14px; font-weight: 600; }}
        QLabel#issueHint {{ color: {muted}; }}
        QPushButton#issueReview {{ background: {"rgba(255,255,255,24)" if dark else "rgba(255,255,255,190)"}; border: 1px solid {line}; border-radius: 9px; padding: 8px 12px; font-weight: 600; }}
        QPushButton#passwordEye {{ background: transparent; border: 1px solid {line}; border-radius: 9px; font-size: 16px; padding: 0; }}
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
        QPushButton#windowClose, QPushButton#windowMin {{ border: none; border-radius: 6px; padding: 0; min-width: 13px; min-height: 13px; max-width: 13px; max-height: 13px; }}
        QPushButton#windowClose {{ background: #ff625a; }}
        QPushButton#windowClose:hover {{ background: #ff8079; }}
        QPushButton#windowMin {{ background: #ffbd44; }}
        QPushButton#windowMin:hover {{ background: #ffd06c; }}
        QPushButton#primary {{ background: {blue}; color: white; border: 0; border-radius: 11px; padding: 12px 18px; font-weight: 600; }}
        QPushButton#primary:hover {{ background: {"#409cff" if dark else "#0068d9"}; }}
        QPushButton#primary:disabled {{ background: {line}; color: {muted}; }}
        QPushButton#settings {{ background: {"rgba(255,255,255,26)" if dark else "rgba(255,255,255,175)"}; border-radius: 19px; padding: 4px; font-size: 19px; }}
        QMenu {{ background: {card}; color: {text}; border: 1px solid {line}; border-radius: 12px; padding: 7px; }}
        QMenu::item {{ padding: 9px 22px; border-radius: 7px; }}
        QMenu::item:selected {{ background: {blue}; color: white; }}
        QPlainTextEdit {{ background: {log}; color: {text}; border: 1px solid {line}; border-radius: 12px; padding: 10px; }}
        QTableWidget {{ background: {log}; alternate-background-color: {"rgba(255, 255, 255, 9)" if dark else "rgba(255, 255, 255, 150)"}; color: {text}; border: 1px solid {line}; border-radius: 13px; gridline-color: {line}; selection-background-color: {blue}; }}
        QTableWidget#resultTable {{ background: {"rgba(36, 43, 57, 190)" if dark else "rgba(249, 252, 255, 205)"}; alternate-background-color: {"rgba(255, 255, 255, 10)" if dark else "rgba(225, 235, 250, 90)"}; border: 1px solid {"rgba(255, 255, 255, 62)" if dark else "rgba(255, 255, 255, 230)"}; border-radius: 22px; padding: 6px; selection-background-color: {"rgba(65, 137, 245, 115)" if dark else "rgba(60, 130, 235, 85)"}; }}
        QTableWidget#resultTable::item {{ border: 0; border-bottom: 1px solid rgba(135,155,185,30); padding: 5px 8px; }}
        QTableWidget#resultTable::item:selected {{ background: transparent; color: {text}; border: 1px solid {blue}; border-radius: 6px; }}
        QTableWidget#resultTable::item:hover {{ background: {"rgba(255, 255, 255, 15)" if dark else "rgba(45, 110, 200, 16)"}; }}
        QTableWidget#resultTable QHeaderView::section {{ background: {"rgba(255, 255, 255, 13)" if dark else "rgba(255, 255, 255, 105)"}; color: {muted}; border: 0; border-bottom: 1px solid {line}; padding: 11px 8px; font-weight: 600; }}
        QTableWidget#resultTable QScrollBar:vertical {{ background: transparent; width: 9px; margin: 8px 2px 8px 0; }}
        QTableWidget#resultTable QScrollBar::handle:vertical {{ background: {"rgba(205, 220, 245, 92)" if dark else "rgba(90, 120, 165, 105)"}; border-radius: 4px; min-height: 38px; }}
        QTableWidget#resultTable QScrollBar::handle:vertical:hover {{ background: {"rgba(205, 225, 255, 155)" if dark else "rgba(65, 105, 165, 165)"}; }}
        QTableWidget#resultTable QScrollBar::add-line:vertical, QTableWidget#resultTable QScrollBar::sub-line:vertical {{ height: 0; border: 0; }}
        QTableWidget#resultTable QScrollBar::add-page:vertical, QTableWidget#resultTable QScrollBar::sub-page:vertical {{ background: transparent; }}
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

    def __init__(self, browsers, wallets, add_password=False):
        super().__init__()
        self.browsers, self.wallets = browsers, wallets
        self.add_password = add_password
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
            args = ["--tokens"]
            if self.add_password:
                args.append("--refresh-export")
            else:
                args.append("--no-add-password")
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


class WindowBar(QFrame):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and getattr(self, "_drag_offset", None) is not None:
            self.window().move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class Window(QWidget):
    def __init__(self, setup=False):
        super().__init__()
        self.setup = setup
        self.worker = None
        self.issues = {}
        self.add_password_on_next_scan = False
        self.pending_wallet_passwords = []
        self.password_retry_active = False
        self.session_passwords = {}
        self.close_when_finished = False
        self.output_line = ""
        self.balance_started_at = None
        self.log_follow = True
        self.log_programmatic_scroll = False
        self.result_keys = set()
        from capital_prices import read_prices
        self.prices = read_prices()
        self.setObjectName("root")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowTitle("OneWallet Setup" if setup else "OneWallet")
        QApplication.instance().installEventFilter(self)
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(760, min(430, screen.height()))
        self.resize(min(940 if not setup else 760, screen.width()), min(600 if not setup else 460, screen.height()))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        card = QFrame()
        card.setObjectName("card")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(38)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 95))
        card.setGraphicsEffect(shadow)
        body = QVBoxLayout(card)
        body.setContentsMargins(32, 16, 32, 30)
        body.setSpacing(15)
        window_bar = WindowBar()
        window_bar.setObjectName("windowBar")
        window_bar.setMinimumHeight(32)
        window_row = QHBoxLayout(window_bar)
        window_row.setContentsMargins(0, 0, 0, 0)
        window_row.setSpacing(8)
        close_control = QPushButton()
        close_control.setObjectName("windowClose")
        close_control.setToolTip("Close")
        close_control.setAccessibleName("Close window")
        close_control.setFixedSize(13, 13)
        close_control.clicked.connect(self.close)
        window_row.addWidget(close_control)
        minimize_control = QPushButton()
        minimize_control.setObjectName("windowMin")
        minimize_control.setToolTip("Minimize")
        minimize_control.setAccessibleName("Minimize window")
        minimize_control.setFixedSize(13, 13)
        minimize_control.clicked.connect(self.showMinimized)
        window_row.addWidget(minimize_control)
        window_row.addStretch()
        window_name = QLabel("OneWallet")
        window_name.setObjectName("windowName")
        window_name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        window_row.addWidget(window_name)
        window_row.addStretch()
        window_row.addSpacing(34)
        body.addWidget(window_bar)
        body.addSpacing(8)
        title = QLabel("OneWallet")
        self.title_label = title
        font = QFont(self.font())
        font.setPointSize(font.pointSize() + 12)
        font.setWeight(QFont.Weight.DemiBold)
        title.setFont(font)
        header = QHBoxLayout()
        header.addWidget(title, 1)
        if not setup:
            version_label = QLabel(f"v{APP_VERSION}")
            version_label.setStyleSheet("color: #ffffff; font-size: 12px;")
            header.addWidget(version_label)
            self.settings_button = QPushButton("⚙")
            self.settings_button.setObjectName("settings")
            self.settings_button.setToolTip("Settings")
            self.settings_button.setAccessibleName("Settings")
            self.settings_button.setFixedSize(38, 38)
            self.settings_button.clicked.connect(self.show_settings)
            header.addWidget(self.settings_button)
        body.addLayout(header)
        if setup:
            main_body = body
        else:
            self.page_stack = QStackedWidget()
            self.main_page = QWidget()
            main_body = QVBoxLayout(self.main_page)
            main_body.setContentsMargins(0, 0, 0, 0)
            main_body.setSpacing(13)
            self.page_stack.addWidget(self.main_page)
            body.addWidget(self.page_stack, 1)
        subtitle = QLabel("Set up secure local scanning." if setup else "A clear view of every wallet on this computer.")
        subtitle.setObjectName("muted")
        main_body.addWidget(subtitle)
        if not setup:
            self.saved_banner = QFrame()
            self.saved_banner.setObjectName("savedBanner")
            saved_row = QHBoxLayout(self.saved_banner)
            saved_row.setContentsMargins(16, 10, 12, 10)
            self.saved_label = QLabel("Saved results are ready")
            saved_row.addWidget(self.saved_label, 1)
            self.saved_button = QPushButton("View saved results")
            self.saved_button.clicked.connect(lambda: self.tabs.setCurrentWidget(self.capital_page))
            saved_row.addWidget(self.saved_button)
            self.saved_banner.hide()
            main_body.addWidget(self.saved_banner)
        self.status = QLabel("Ready to install" if setup else "Choose what to scan")
        self.status.setObjectName("muted")
        main_body.addWidget(self.status)
        if not setup:
            from holder_access import vault_path
            from premium_access import has_developer_access, has_scanner_access, scanner_gate_enabled
            self.access_status = QLabel("Scanning is free" if not scanner_gate_enabled() else "Scanner access: developer" if has_developer_access() else "Scanner access: premium" if has_scanner_access() else "Solana access key: imported" if vault_path().is_file() else "Solana access key: not imported")
            self.access_status.setObjectName("muted")
            main_body.addWidget(self.access_status)
            self.issue_banner = QFrame()
            self.issue_banner.setObjectName("issueBanner")
            issue_strip = QHBoxLayout(self.issue_banner)
            issue_strip.setContentsMargins(16, 12, 14, 12)
            issue_copy = QVBoxLayout()
            self.issue_banner_title = QLabel("Wallets need attention")
            self.issue_banner_title.setObjectName("issueHeading")
            issue_copy.addWidget(self.issue_banner_title)
            issue_banner_hint = QLabel("Other wallets can still finish scanning.")
            issue_banner_hint.setObjectName("issueHint")
            issue_copy.addWidget(issue_banner_hint)
            issue_strip.addLayout(issue_copy, 1)
            issue_review = QPushButton("Review")
            issue_review.setObjectName("issueReview")
            issue_review.clicked.connect(lambda: self.tabs.setCurrentIndex(self.issue_tab_index))
            issue_strip.addWidget(issue_review)
            self.issue_banner.hide()
            main_body.addWidget(self.issue_banner)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        main_body.addWidget(self.progress)
        self.progress_label = QLabel("Preparing balance scan…")
        self.progress_label.setObjectName("muted")
        self.progress_label.hide()
        main_body.addWidget(self.progress_label)
        self.tabs = QTabWidget() if not setup else None
        if self.tabs:
            overview = QScrollArea()
            overview.setWidgetResizable(True)
            overview.setFrameShape(QFrame.Shape.NoFrame)
            overview.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }")
            overview_content = QWidget()
            overview_layout = QVBoxLayout(overview_content)
            self.scan_scroll = overview
            self.scan_content = overview_content
            overview_layout.setContentsMargins(0, 12, 0, 0)
            quick_heading = QLabel("Scan now")
            quick_heading.setFont(QFont(self.font().family(), self.font().pointSize() + 7, QFont.Weight.DemiBold))
            overview_layout.addWidget(quick_heading)
            quick_scope = QLabel("All browsers · All wallets")
            quick_scope.setObjectName("muted")
            overview_layout.addWidget(quick_scope)
            customize = QPushButton("Choose what to scan  ▾")
            overview_layout.addWidget(customize)
            choices = QWidget()
            choices_layout = QVBoxLayout(choices)
            choices_layout.setContentsMargins(0, 0, 0, 0)
            self.browser_boxes = self.add_choices(choices_layout, "Browsers", ("Chrome", "Brave", "Chromium"), "All browsers")
            self.wallet_boxes = self.add_choices(choices_layout, "Wallets", ("Phantom", "MetaMask", "Backpack", "Solflare", "Rabby", "Doge Labs", "Plug", "TON", "Uniswap", "DPal", "Exodus"), "All wallets")
            def update_scope():
                browsers = len(self.selected(self.browser_boxes))
                wallets = len(self.selected(self.wallet_boxes))
                quick_scope.setText(f"{browsers} browser{'s' if browsers != 1 else ''} · {wallets} wallet types")
            for box in (*self.browser_boxes.values(), *self.wallet_boxes.values()):
                box.toggled.connect(update_scope)
            update_scope()
            choices.hide()
            overview_layout.addWidget(choices)
            def toggle_choices():
                choices.setVisible(not choices.isVisible())
                customize.setText("Hide scan choices  ▴" if choices.isVisible() else "Choose what to scan  ▾")
                QTimer.singleShot(0, self.fit_scan_window)
            customize.clicked.connect(toggle_choices)
            overview_layout.addStretch()
            overview.setWidget(overview_content)
            self.tabs.addTab(overview, "Scan")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(800)
        self.log.setPlaceholderText("Setup messages appear here." if setup else "Scan progress appears here.")
        self.log.verticalScrollBar().valueChanged.connect(self.on_log_scroll)
        if self.tabs:
            results = QWidget()
            results_layout = QVBoxLayout(results)
            results_layout.setContentsMargins(0, 12, 0, 0)
            self.result_summary = QLabel("No scan results yet")
            self.result_summary.setObjectName("muted")
            results_layout.addWidget(self.result_summary)
            self.result_table = QTableWidget(0, 4)
            self.result_table.setObjectName("resultTable")
            self.result_table.setItemDelegate(OutlineSelectionDelegate(self.result_table))
            self.result_table.setHorizontalHeaderLabels(["Network", "Asset", "Balance", "Address"])
            for column in range(3):
                self.result_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.result_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            header = self.result_table.horizontalHeader()
            self.result_table.hideColumn(0)
            header.hide()
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            header.resizeSection(1, 180)
            header.resizeSection(2, 190)
            self.result_table.setIconSize(QSize(34, 34))
            header.setStretchLastSection(False)
            header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.result_table.horizontalHeaderItem(2).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.result_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
            self.result_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
            self.result_table.setAlternatingRowColors(False)
            self.result_table.setShowGrid(False)
            self.result_table.verticalHeader().hide()
            self.result_table.verticalHeader().setDefaultSectionSize(48)
            self.result_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.result_table.customContextMenuRequested.connect(self.show_result_menu)
            QShortcut(QKeySequence.StandardKey.Copy, self.result_table, activated=self.copy_results)
            results_layout.addWidget(self.result_table)
            self.tabs.addTab(results, "Results")
            self.tabs.setTabVisible(self.tabs.indexOf(results), False)
            issues_page = QWidget()
            issues_layout = QVBoxLayout(issues_page)
            issues_layout.setContentsMargins(0, 12, 0, 0)
            issues_layout.setSpacing(12)
            issues_heading = QLabel("Wallets needing attention")
            issues_heading.setObjectName("issueHeading")
            issues_layout.addWidget(issues_heading)
            issues_hint = QLabel("Enter the passwords for these wallets, then continue. If a wallet still cannot be opened, its saved format may not be supported yet. Completed balance checks stay saved.")
            issues_hint.setObjectName("issueHint")
            issues_hint.setWordWrap(True)
            issues_layout.addWidget(issues_hint)
            self.issue_retry = QPushButton("Enter wallet passwords")
            self.issue_retry.setObjectName("primary")
            self.issue_retry.clicked.connect(self.retry_with_password)
            issues_layout.addWidget(self.issue_retry)
            self.issue_table = QTableWidget(0, 3)
            self.issue_table.setHorizontalHeaderLabels(["Wallet", "Browser profile", "What happened"])
            self.issue_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            self.issue_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.issue_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            self.issue_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.issue_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self.issue_table.setAlternatingRowColors(True)
            self.issue_table.setShowGrid(False)
            self.issue_table.verticalHeader().hide()
            self.issue_table.verticalHeader().setDefaultSectionSize(38)
            issues_layout.addWidget(self.issue_table, 1)
            self.issue_tab_index = self.tabs.addTab(issues_page, "Needs attention")
            self.tabs.setTabVisible(self.issue_tab_index, False)
            capital = QWidget()
            self.capital_page = capital
            capital_layout = QVBoxLayout(capital)
            capital_layout.setContentsMargins(0, 12, 0, 0)
            total_card = QFrame()
            self.capital_total_card = total_card
            total_card.setObjectName("capitalTotalCard")
            total_row = QHBoxLayout(total_card)
            total_row.setContentsMargins(18, 12, 18, 12)
            self.capital_count = QLabel("Balances found")
            total_row.addWidget(self.capital_count, 1)
            self.capital_total = QLabel("+$0.00")
            self.capital_total.setObjectName("capitalTotalValue")
            total_row.addWidget(self.capital_total)
            capital_layout.addWidget(total_card)
            total_card.hide()
            self.capital_summary = QLabel("Complete a scan to see valued balances")
            self.capital_summary.setObjectName("muted")
            capital_layout.addWidget(self.capital_summary)
            self.capital_table = QTableWidget(0, 5)
            self.capital_table.setObjectName("resultTable")
            self.capital_table.setItemDelegate(OutlineSelectionDelegate(self.capital_table))
            self.capital_table.setIconSize(QSize(34, 34))
            self.capital_table.setHorizontalHeaderLabels(["USD", "Network", "Asset", "Balance", "Address"])
            for column in range(4):
                self.capital_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.capital_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
            capital_header = self.capital_table.horizontalHeader()
            capital_header.moveSection(capital_header.visualIndex(2), 0)
            capital_header.moveSection(capital_header.visualIndex(1), 1)
            capital_header.hide()
            self.capital_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.capital_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
            self.capital_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
            self.capital_table.setAlternatingRowColors(False)
            self.capital_table.setShowGrid(False)
            self.capital_table.verticalHeader().hide()
            self.capital_table.verticalHeader().setDefaultSectionSize(48)
            self.capital_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.capital_table.customContextMenuRequested.connect(lambda point: self.show_table_menu(self.capital_table, point))
            QShortcut(QKeySequence.StandardKey.Copy, self.capital_table, activated=lambda: self.copy_table(self.capital_table))
            capital_layout.addWidget(self.capital_table)
            self.tabs.addTab(capital, "Results")
            console_page = QWidget()
            console_layout = QVBoxLayout(console_page)
            console_layout.setContentsMargins(0, 8, 0, 0)
            console_layout.addWidget(self.log, 1)
            self.resume_scroll_button = QPushButton("↓  Jump to latest · Resume autoscroll")
            self.resume_scroll_button.clicked.connect(self.resume_log_autoscroll)
            self.resume_scroll_button.hide()
            console_layout.addWidget(self.resume_scroll_button)
            self.tabs.addTab(console_page, "Console")
            main_body.addWidget(self.tabs, 1)
            self.load_results()
            if self.has_saved_results:
                self.tabs.setCurrentIndex(0)
                self.status.setText("Saved results ready")
        else:
            main_body.addWidget(self.log, 1)
        self.button = QPushButton("Install wallet tools" if setup else "Start scan")
        self.button.setObjectName("primary")
        self.button.clicked.connect(self.start)
        actions = QHBoxLayout()
        if not setup:
            self.import_key_button = QPushButton("Import Solana key")
            self.import_key_button.clicked.connect(self.import_access_key)
            self.import_key_button.setVisible(scanner_gate_enabled() and not vault_path().is_file() and not has_scanner_access())
            actions.addWidget(self.import_key_button)
        actions.addWidget(self.button, 1)
        if not setup:
            self.stop_button = QPushButton("Stop scan")
            self.stop_button.clicked.connect(self.stop_scan)
            self.stop_button.hide()
            actions.addWidget(self.stop_button)
        main_body.addLayout(actions)
        if not setup:
            self.tabs.currentChanged.connect(self.update_issue_view)
            self.tabs.currentChanged.connect(lambda _: QTimer.singleShot(0, self.resize_for_tab))
        if not setup:
            self.settings_page = QScrollArea()
            self.settings_page.setWidgetResizable(True)
            self.settings_page.setFrameShape(QFrame.Shape.NoFrame)
            self.settings_page.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }")
            self.settings_content = QWidget()
            settings = QVBoxLayout(self.settings_content)
            settings.setContentsMargins(4, 22, 4, 0)
            settings.setSpacing(14)
            wallet_heading = QLabel("Wallet")
            wallet_heading.setFont(QFont(self.font().family(), self.font().pointSize() + 3, QFont.Weight.DemiBold))
            settings.addWidget(wallet_heading)
            wallet_detail = QLabel("Manage the Solana key used to check access before a scan.")
            wallet_detail.setObjectName("muted")
            settings.addWidget(wallet_detail)
            settings_import = QPushButton("Import or replace Solana key")
            settings_import.clicked.connect(self.import_access_key)
            settings.addWidget(settings_import)
            cache_import = QPushButton("Import saved balance cache")
            cache_import.clicked.connect(self.import_balance_cache)
            settings.addWidget(cache_import)
            settings.addSpacing(24)
            app_heading = QLabel("App")
            app_heading.setFont(QFont(self.font().family(), self.font().pointSize() + 3, QFont.Weight.DemiBold))
            settings.addWidget(app_heading)
            settings_detail = QLabel("Remove OneWallet and its local desktop data from this computer.")
            settings_detail.setObjectName("muted")
            settings.addWidget(settings_detail)
            uninstall_button = QPushButton("Uninstall OneWallet")
            uninstall_button.setStyleSheet("color: #d65f63;")
            uninstall_button.clicked.connect(self.uninstall_app)
            settings.addWidget(uninstall_button)
            settings.addStretch()
            self.settings_page.setWidget(self.settings_content)
            self.page_stack.addWidget(self.settings_page)
        outer.addWidget(card)
        if not setup:
            self.drag_surfaces = {self, card, self.main_page, self.page_stack, self.tabs,
                                  overview_content, overview.viewport(), results, capital,
                                  self.settings_content, self.settings_page.viewport()}
            self.resize_grip = QSizeGrip(self)
            self.resize_grip.setFixedSize(20, 20)
            self.resize_grip.raise_()
            QTimer.singleShot(0, self.fit_scan_window)

    def fit_scan_window(self):
        if not hasattr(self, "scan_scroll"):
            return
        self.scan_content.layout().activate()
        available = self.screen().availableGeometry()
        chrome_height = self.height() - self.scan_scroll.viewport().height()
        needed = chrome_height + self.scan_content.sizeHint().height() + 8
        self.resize(self.width(), min(available.height(), max(self.minimumHeight(), needed)))
        self.move(self.x(), max(available.top(), min(self.y(), available.bottom() - self.height() + 1)))

    def resize_for_tab(self):
        if self.tabs.currentIndex() == 0:
            self.fit_scan_window()
            return
        available = self.screen().availableGeometry()
        self.resize(self.width(), min(860, available.height()))
        self.move(self.x(), max(available.top(), min(self.y(), available.bottom() - self.height() + 1)))

    def fit_settings_window(self):
        self.settings_content.layout().activate()
        available = self.screen().availableGeometry()
        chrome_height = self.height() - self.settings_page.viewport().height()
        needed = chrome_height + self.settings_content.sizeHint().height() + 8
        self.resize(self.width(), min(available.height(), max(self.minimumHeight(), needed)))
        self.move(self.x(), max(available.top(), min(self.y(), available.bottom() - self.height() + 1)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "resize_grip"):
            self.resize_grip.move(self.width() - 25, self.height() - 25)

    def add_choices(self, layout, title, names, all_label):
        panel = QFrame()
        panel.setObjectName("choicePanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 14, 18, 14)
        panel_layout.setSpacing(7)
        heading = QLabel(title)
        heading.setFont(QFont(self.font().family(), self.font().pointSize(), QFont.Weight.DemiBold))
        panel_layout.addWidget(heading)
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
        panel_layout.addLayout(grid)
        layout.addWidget(panel)
        return boxes

    @staticmethod
    def selected(boxes):
        return [name for name, box in boxes.items() if box.isChecked()]

    def show_settings(self):
        showing_settings = self.page_stack.currentWidget() is self.settings_page
        self.page_stack.setCurrentWidget(self.main_page if showing_settings else self.settings_page)
        self.title_label.setText("OneWallet" if showing_settings else "Settings")
        self.settings_button.setText("⚙" if showing_settings else "←")
        self.settings_button.setToolTip("Settings" if showing_settings else "Back to scanner")
        self.settings_button.setAccessibleName("Settings" if showing_settings else "Back to scanner")
        QTimer.singleShot(0, self.resize_for_tab if showing_settings else self.fit_settings_window)

    def import_balance_cache(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "OneWallet", "Stop the scan before importing a balance cache.")
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Import balance cache", str(Path.home()),
                                                   "Balance cache (*.sqlite3.gpg *.sqlite3);;All files (*)")
        if not filename:
            return
        from cache_backup import PassphraseRequired, import_backup
        try:
            counts = import_backup(filename)
        except PassphraseRequired:
            password, accepted = QInputDialog.getText(self, "Backup password", "Enter the backup password:",
                                                       QLineEdit.EchoMode.Password)
            if not accepted:
                return
            try:
                counts = import_backup(filename, password)
            except Exception as error:
                QMessageBox.warning(self, "OneWallet", f"Could not import balance cache ({type(error).__name__}).")
                return
        except Exception as error:
            QMessageBox.warning(self, "OneWallet", f"Could not import balance cache ({type(error).__name__}).")
            return
        QMessageBox.information(self, "OneWallet", f"Imported {sum(counts.values())} cached checks. Start a scan to show the saved balances.")

    def import_access_key(self):
        from holder_access import import_private_key, vault_path
        dialog = QDialog(self)
        dialog.setObjectName("passwordDialog")
        dialog.setWindowTitle("Import Solana key")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Your key stays encrypted on this computer. Enter your OneWallet password before each scan."))
        fields = []
        for label in ("Solana private key", "OneWallet password", "Confirm password"):
            layout.addWidget(QLabel(label))
            field = QLineEdit()
            field.setEchoMode(QLineEdit.EchoMode.Password)
            layout.addWidget(field)
            fields.append(field)
        key_field, password_field, confirm_field = fields
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(dialog.reject)
        save = QPushButton("Import key")
        save.setObjectName("primary")
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

        def save_key():
            if password_field.text() != confirm_field.text():
                QMessageBox.warning(dialog, "Import Solana key", "Passwords do not match.")
                return
            replace = False
            if vault_path().exists():
                replace = QMessageBox.question(dialog, "Replace imported key", "Replace the Solana key already imported on this computer?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
                if not replace:
                    return
            try:
                import_private_key(key_field.text(), password_field.text(), replace=replace)
            except (ValueError, FileExistsError, OSError) as exc:
                QMessageBox.warning(dialog, "Import Solana key", str(exc))
                return
            self.access_status.setText("Solana access key: imported")
            self.import_key_button.hide()
            self.status.setText("Solana key imported. Ready to check holdings before scanning.")
            dialog.accept()

        save.clicked.connect(save_key)
        dialog.exec()

    def uninstall_app(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Uninstall OneWallet", "Stop the current scan before uninstalling.")
            return
        choice = QMessageBox.question(
            self, "Uninstall OneWallet",
            "Permanently remove OneWallet and its saved passwords, wallet exports, and balance history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        try:
            from uninstall_onewallet import uninstall
            uninstall()
        except Exception as exc:
            QMessageBox.warning(self, "Uninstall OneWallet", str(exc))
            return
        QMessageBox.information(self, "Uninstall OneWallet", "OneWallet data was removed.")
        QApplication.quit()

    def start(self):
        if self.setup and self.button.text() == "Open Wallet Scanner":
            subprocess.Popen([str(ROOT / "run_wallet_scanner.sh")])
            self.close()
            return
        if not self.setup and not self.password_retry_active and not (Path.home() / "phantom-vault-passwords.json.gpg").is_file():
            self.retry_with_password(initial=True)
            return
        self.button.setEnabled(False)
        if not self.setup:
            self.stop_button.setEnabled(True)
            self.stop_button.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        self.balance_started_at = None
        self.progress_label.setText("Preparing balance scan…")
        self.progress_label.show()
        if self.setup:
            self.worker = SetupWorker()
            self.worker.status.connect(self.set_status)
            self.worker.done.connect(self.finish)
        else:
            self.saved_banner.hide()
            self.issues.clear()
            self.issue_table.setRowCount(0)
            self.issue_banner.hide()
            self.tabs.setTabVisible(self.issue_tab_index, False)
            self.issue_retry.setEnabled(False)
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
                self.stop_button.hide()
                self.progress.setRange(0, 1)
                return
            self.worker = ScanWorker(browsers, wallets, self.add_password_on_next_scan)
            self.add_password_on_next_scan = False
            self.worker.output.connect(self.append_output)
            self.worker.question.connect(self.ask)
            self.worker.prices_ready.connect(self.set_prices)
            self.worker.finished_scan.connect(self.finish)
            self.set_status("Scanning…")
        self.worker.start()

    def stop_scan(self):
        if isinstance(self.worker, ScanWorker) and self.worker.isRunning():
            self.stop_button.setEnabled(False)
            self.status.setText("Stopping scan…")
            self.worker.cancel()

    def ask(self, label, secret):
        if self.password_retry_active:
            if label.startswith("Add another wallet password?"):
                self.worker.respond("y" if self.pending_wallet_passwords else "n")
                return
            if label.startswith("Wallet password to save") and self.pending_wallet_passwords:
                self.worker.respond(self.pending_wallet_passwords.pop(0))
                return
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
        password_file_prompt = secret and "password-file encryption password" in label.casefold()
        title = QLabel("Unlock saved password list" if password_file_prompt else "Enter password" if secret else "Your answer")
        title.setFont(QFont(self.font().family(), self.font().pointSize() + 4, QFont.Weight.DemiBold))
        content.addWidget(title)
        hint = QLabel("Enter the password that protects your saved wallet password list. This is separate from your wallet passwords." if password_file_prompt else label)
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
                line = line.strip()
                self.add_result_line(line)
                self.add_issue_line(line)
                self.add_progress_line(line)
        scrollbar = self.log.verticalScrollBar()
        previous_position = scrollbar.value()
        self.log_programmatic_scroll = True
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(message)
        if self.log_follow:
            scrollbar.setValue(scrollbar.maximum())
        else:
            scrollbar.setValue(previous_position)
        self.log_programmatic_scroll = False

    def on_log_scroll(self, position):
        if self.tabs and not self.log_programmatic_scroll and self.log_follow and position < self.log.verticalScrollBar().maximum():
            self.log_follow = False
            self.resume_scroll_button.show()

    def resume_log_autoscroll(self):
        self.log_follow = True
        self.resume_scroll_button.hide()
        self.log_programmatic_scroll = True
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        self.log_programmatic_scroll = False

    def add_progress_line(self, line):
        match = re.fullmatch(r"Balance progress: (\d+)/(\d+)", line)
        if not match:
            return
        done, total = map(int, match.groups())
        if done == 0:
            self.balance_started_at = time.monotonic()
        self.progress.setRange(0, total + 1)
        self.progress.setValue(min(done, total))
        if total == 0:
            self.progress_label.setText("No balance checks needed · cached results are current")
            return
        remaining = "Estimating time…"
        elapsed = time.monotonic() - self.balance_started_at if self.balance_started_at else 0
        if done > 0 and elapsed >= 10:
            seconds = round(elapsed * (total - done) / done)
            remaining = f"About {max(1, round(seconds / 60))} min remaining" if seconds >= 60 else f"About {max(1, seconds)} sec remaining"
        self.progress_label.setText(f"Balance checks: {done:,} of {total:,} · {remaining}")

    def add_issue_line(self, line):
        wallets = r"Doge Labs|MetaMask|Backpack|Solflare|Uniswap|Phantom|Exodus|Rabby|Plug|DPal|TON"
        browsers = r"chrome|brave-system|brave|chromium-system|chromium"
        match = re.fullmatch(rf"(?P<source>(?:{browsers})/.+?) (?P<wallet>{wallets}): failed(?: \((?P<reason>[^)]+)\))?", line)
        if not match:
            match = re.fullmatch(rf"UNEXPORTED: (?P<wallet>{wallets}) (?P<source>(?:{browsers})/.+?) (?:master key|vault) \((?P<reason>[^)]+)\)", line)
        if not match:
            match = re.fullmatch(rf"UNEXPORTED (?P<wallet>{wallets}) (?P<source>(?:{browsers})/.+?): (?P<reason>.+)", line)
        if match:
            self.record_issue(match.group("source"), match.group("wallet"), match.group("reason") or "failed")
        elif line.startswith("DERIVATION ERROR"):
            self.record_issue("Saved wallet", "Address generation", "Could not derive an address")

    def record_issue(self, source, wallet, reason):
        key = (source, wallet)
        browser, _, profile = source.partition("/")
        browser_name = {"chrome": "Chrome", "brave": "Brave", "brave-system": "Brave (system)",
                        "chromium": "Chromium", "chromium-system": "Chromium (system)"}.get(browser, "Saved wallet")
        profile_name = profile if re.fullmatch(r"Default|Profile \d+", profile) else "Other profile"
        location = f"{browser_name} · {profile_name}" if profile else browser_name
        explanation = "Saved passwords did not unlock it" if "no saved password worked" in reason.lower() else "Could not open saved wallet"
        if key in self.issues:
            row = self.issues[key]
        else:
            row = self.issue_table.rowCount()
            self.issue_table.insertRow(row)
            self.issue_table.setItem(row, 0, QTableWidgetItem(wallet))
            self.issue_table.setItem(row, 1, QTableWidgetItem(location))
            self.issues[key] = row
        self.issue_table.setItem(row, 2, QTableWidgetItem(explanation))
        count = len(self.issues)
        self.issue_banner_title.setText(f"{count} wallet{'s' if count != 1 else ''} need{'s' if count == 1 else ''} attention")
        self.tabs.setTabVisible(self.issue_tab_index, True)
        self.tabs.setTabText(self.issue_tab_index, f"Needs attention ({count})")
        self.update_issue_view()

    def update_issue_view(self):
        on_issues = self.tabs.currentIndex() == self.issue_tab_index
        self.issue_banner.setVisible(bool(self.issues) and not on_issues)
        self.button.setVisible(not on_issues)

    def retry_with_password(self, initial=False):
        if self.worker and self.worker.isRunning():
            return
        password_file = Path.home() / "phantom-vault-passwords.json.gpg"
        saved_passwords = []
        if password_file.is_file():
            passphrase = self.session_passwords.get("password_file")
            if not passphrase:
                passphrase, accepted = QInputDialog.getText(self, "Saved passwords", "Unlock your saved password list:", QLineEdit.EchoMode.Password)
                if not accepted:
                    return
            try:
                from export_phantom import gpg_bytes
                saved_data = json.loads(gpg_bytes(password_file.read_bytes(), passphrase, decrypt_mode=True))
                if saved_data.get("format") != "phantom-passwords-v1" or not isinstance(saved_data.get("passwords"), list) or not all(isinstance(item, str) for item in saved_data["passwords"]):
                    raise ValueError("Invalid password list")
                saved_passwords = saved_data["passwords"]
            except Exception:
                QMessageBox.warning(self, "Saved passwords", "Could not unlock the saved password list. Check its encryption password and try again.")
                self.session_passwords.pop("password_file", None)
                return
            self.session_passwords["password_file"] = passphrase
        dialog = QDialog(self)
        dialog.setObjectName("passwordDialog")
        dialog.setWindowTitle("Wallet passwords")
        dialog.setMinimumWidth(440)
        dialog.setMaximumHeight(self.screen().availableGeometry().height() - 24)
        shell = QVBoxLayout(dialog)
        shell.setContentsMargins(22, 22, 22, 22)
        card = QFrame()
        card.setObjectName("card")
        content = QVBoxLayout(card)
        content.setContentsMargins(24, 24, 24, 24)
        content.setSpacing(14)
        count = len(self.issues)
        title = QLabel("Add wallet passwords" if initial else f"{count} wallet{'s' if count != 1 else ''} could not be unlocked")
        title.setFont(QFont(self.font().family(), self.font().pointSize() + 4, QFont.Weight.DemiBold))
        content.addWidget(title)
        hint = QLabel("Add the passwords for all browser wallets you want to check. Add as many as you need, then click Continue." if initial else "Please enter your wallet passwords, then click Continue. Add as many as you need.")
        hint.setObjectName("muted")
        content.addWidget(hint)
        saved_label = QLabel(f"{len(saved_passwords)} wallet password{'s' if len(saved_passwords) != 1 else ''} already saved in OneWallet")
        saved_label.setObjectName("issueHeading")
        content.addWidget(saved_label)
        password_list = QScrollArea()
        password_list.setWidgetResizable(True)
        password_list.setFrameShape(QFrame.Shape.NoFrame)
        password_list.setStyleSheet("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }")
        list_content = QWidget()
        list_layout = QVBoxLayout(list_content)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(8)
        def password_row(value="", placeholder="", readonly=False):
            row = QHBoxLayout()
            field = QLineEdit()
            field.setText(value)
            field.setPlaceholderText(placeholder)
            field.setReadOnly(readonly)
            field.setEchoMode(QLineEdit.EchoMode.Password)
            row.addWidget(field, 1)
            eye = QPushButton("👁")
            eye.setObjectName("passwordEye")
            eye.setFixedSize(40, 40)
            eye.setToolTip("Show or hide password")
            eye.setAccessibleName("Show password")
            def toggle():
                showing = field.echoMode() == QLineEdit.EchoMode.Password
                field.setEchoMode(QLineEdit.EchoMode.Normal if showing else QLineEdit.EchoMode.Password)
                eye.setAccessibleName("Hide password" if showing else "Show password")
            eye.clicked.connect(toggle)
            row.addWidget(eye)
            list_layout.addLayout(row)
            return field
        for saved in saved_passwords:
            password_row(saved, readonly=True)
        password_list.setWidget(list_content)
        content.addWidget(password_list)
        fields = []
        def fit_password_list():
            rows = len(saved_passwords) + len(fields)
            available = max(100, dialog.maximumHeight() - 340)
            password_list.setFixedHeight(min(available, rows * 52 + 8))
            dialog.adjustSize()
        def add_entry():
            field = password_row(placeholder=f"New wallet password {len(fields) + 1}")
            fields.append(field)
            fit_password_list()
            field.setFocus()
        add_entry()
        add_more = QPushButton("+ Add another password")
        add_more.clicked.connect(add_entry)
        content.addWidget(add_more)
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
        if not dialog.exec():
            return
        passwords = [field.text() for field in fields if field.text()]
        if not passwords:
            QMessageBox.warning(self, "Wallet passwords", "Enter at least one wallet password to continue.")
            return
        self.pending_wallet_passwords = passwords
        self.password_retry_active = True
        self.add_password_on_next_scan = True
        self.tabs.setCurrentIndex(0)
        self.start()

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
        self.style_holding(row)
        self.sort_results_by_value()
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
                self.style_holding(row)
            self.result_summary.setText(f"Saved results: {len(self.result_keys)} nonzero balance{'s' if len(self.result_keys) != 1 else ''}")
            self.sort_results_by_value()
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
        self.sort_results_by_value()
        self.render_capital()

    @staticmethod
    @lru_cache(maxsize=128)
    def asset_icon(ticker):
        marks = {
            "SOL": ("#17151f", '<path fill="#79edc4" d="M10 12h23l-4 4H6zm-4 7h23l4 4H10zm4 7h23l-4 4H6z"/>'),
            "ETH": ("#384668", '<path fill="#dbe3ff" d="m20 5 9 15-9 5-9-5z"/><path fill="#99b0ff" d="m11 22 9 6 9-6-9 13z"/>'),
            "USDC": ("#2775ca", '<path fill="none" stroke="white" stroke-width="2" d="M13 10q-11 10 0 20m14-20q11 10 0 20m-3-15c-9-5-14 5-4 5s5 10-4 5m4-15v4m0 12v4"/>'),
            "DAI": ("#db981b", '<path fill="none" stroke="white" stroke-width="2.4" d="M14 10h6a10 10 0 010 20h-6zm-5 8h24M9 22h24"/>'),
        }
        color, mark = marks.get(ticker.upper(), ("#66758b", '<path fill="#edf2fa" d="m20 9 11 11-11 11L9 20z"/>'))
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="68" height="68" viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="{color}"/>{mark}</svg>'
        icon = QPixmap()
        icon.loadFromData(svg.encode(), "SVG")
        return QIcon(icon)

    def style_holding(self, row):
        asset = self.result_table.item(row, 1)
        font = asset.font()
        font.setWeight(QFont.Weight.DemiBold)
        asset.setFont(font)
        asset.setIcon(self.asset_icon(asset.text()))
        amount = self.result_table.item(row, 2)
        amount.setForeground(QColor("#f7f8fc"))
        self.result_summary.hide()
        self.result_table.item(row, 2).setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        address = self.result_table.item(row, 3)
        address.setForeground(QColor("#8595aa"))
        address.setToolTip(address.text())

    def sort_results_by_value(self):
        if not self.prices:
            return
        from capital_prices import PRICE_IDS
        rows = []
        for row in range(self.result_table.rowCount()):
            values = [self.result_table.item(row, column).text() for column in range(4)]
            network, asset, amount, _ = values
            coin = self.prices["coins"].get(PRICE_IDS.get((network, asset))) if self.prices else None
            usd = None
            if coin:
                try:
                    if amount.endswith(" base units"):
                        decimals = coin.get("decimals")
                        if isinstance(decimals, int) and 0 <= decimals <= 30:
                            tokens = Decimal(amount.removesuffix(" base units")) / (Decimal(10) ** decimals)
                        else:
                            tokens = None
                    else:
                        tokens = Decimal(amount)
                    if tokens is not None:
                        usd = tokens * Decimal(coin["price"])
                except (InvalidOperation, TypeError, ValueError):
                    pass
            rows.append((usd, values))
        rows.sort(key=lambda item: (item[0] is not None, item[0] or Decimal(0)), reverse=True)
        for row, (_, values) in enumerate(rows):
            for column, value in enumerate(values):
                self.result_table.item(row, column).setText(value)
            self.style_holding(row)

    def render_capital(self):
        from capital_prices import PRICE_IDS
        self.capital_table.setRowCount(0)
        if not self.prices:
            self.capital_summary.setText("USD prices unavailable")
        valued = []
        total_value = Decimal(0)
        unpriced = 0
        for row in range(self.result_table.rowCount()):
            network, asset, amount, address = (self.result_table.item(row, column).text() for column in range(4))
            coin = self.prices["coins"].get(PRICE_IDS.get((network, asset))) if self.prices else None
            if not coin:
                unpriced += 1
                valued.append((None, network, asset, amount, address))
                continue
            try:
                if amount.endswith(" base units"):
                    decimals = coin.get("decimals")
                    if not isinstance(decimals, int) or not 0 <= decimals <= 30:
                        unpriced += 1
                        valued.append((None, network, asset, amount, address))
                        continue
                    tokens = Decimal(amount.removesuffix(" base units")) / (Decimal(10) ** decimals)
                    amount = format(tokens, "f")
                else:
                    tokens = Decimal(amount)
                usd = tokens * Decimal(coin["price"])
            except (InvalidOperation, TypeError, ValueError):
                unpriced += 1
                valued.append((None, network, asset, amount, address))
                continue
            total_value += usd
            valued.append((usd, network, asset, amount, address))
        valued.sort(key=lambda item: item[0] if item[0] is not None else Decimal("-1"), reverse=True)
        for usd, network, asset, amount, address in valued:
            row = self.capital_table.rowCount()
            self.capital_table.insertRow(row)
            for column, value in enumerate((f"＋ ${usd:,.2f}" if usd is not None else "—", network, asset, amount, address)):
                self.capital_table.setItem(row, column, QTableWidgetItem(value))
            ticker_item = self.capital_table.item(row, 2)
            ticker_item.setIcon(self.asset_icon(asset))
            ticker_font = ticker_item.font()
            ticker_font.setWeight(QFont.Weight.DemiBold)
            ticker_item.setFont(ticker_font)
            for column in (0, 3):
                self.capital_table.item(row, column).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                value_item = self.capital_table.item(row, column)
                value_font = value_item.font()
                value_font.setWeight(QFont.Weight.Normal)
                value_item.setFont(value_font)
                value_item.setForeground(QColor("#62F99B" if column == 0 and usd is not None else "#f7f8fc"))
            for column in (1, 4):
                self.capital_table.item(row, column).setForeground(QColor("#f7f8fc"))
            self.capital_table.item(row, 4).setToolTip(address)
        date = datetime.fromtimestamp(self.prices["saved_at"]).strftime("%b %d, %Y at %I:%M %p") if self.prices else None
        total = total_value
        self.capital_count.setText(f"{self.result_table.rowCount()} balances found")
        self.capital_total.setText(f"＋ ${total:,.2f}")
        self.capital_total_card.setVisible(total >= Decimal("0.005"))
        self.capital_summary.setText(f"USD prices from {date}" if date else "USD prices unavailable")
        self.result_summary.show()
        self.result_summary.setText(f"{self.result_table.rowCount()} balances · ${total:,.2f} known value")

    def eventFilter(self, watched, event):
        if watched in getattr(self, "drag_surfaces", ()):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._background_drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event.type() == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton and getattr(self, "_background_drag_offset", None) is not None:
                self.move(event.globalPosition().toPoint() - self._background_drag_offset)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and getattr(self, "_background_drag_offset", None) is not None:
                self._background_drag_offset = None
                return True
        if event.type() == QEvent.Type.MouseButtonPress:
            for name in ("result_table", "capital_table"):
                table = getattr(self, name, None)
                if table is None:
                    continue
                inside = watched is table.viewport()
                if not inside or not table.indexAt(event.position().toPoint()).isValid():
                    table.clearSelection()
        return super().eventFilter(watched, event)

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
        item = self.result_table.itemAt(point)
        if item:
            menu = QMenu(self.result_table)
            menu.addAction("Copy", lambda: QApplication.clipboard().setText(item.text()))
            menu.exec(self.result_table.viewport().mapToGlobal(point))

    def show_table_menu(self, table, point):
        item = table.itemAt(point)
        menu = QMenu(table)
        if item:
            menu.addAction("Copy", lambda: QApplication.clipboard().setText(item.text()))
        if not menu.isEmpty():
            menu.exec(table.viewport().mapToGlobal(point))

    def finish(self, message):
        self.pending_wallet_passwords.clear()
        self.password_retry_active = False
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
            self.issue_retry.setEnabled(bool(self.issues))
            self.tabs.setCurrentIndex(self.issue_tab_index if self.issues else self.tabs.indexOf(self.capital_page))
        if message.startswith("Scan stopped"):
            self.session_passwords.clear()
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if message in ("Ready to scan", "Scan finished") else 0)
        self.progress.hide()
        self.progress_label.hide()
        if not self.setup:
            self.stop_button.hide()
        self.button.setEnabled(self.setup or (bool(self.selected(self.browser_boxes)) and bool(self.selected(self.wallet_boxes))))
        if self.setup and message == "Ready to scan":
            self.button.setText("Open Wallet Scanner")
        if self.close_when_finished:
            self.close()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.close_when_finished = True
            self.status.setText("Stopping scan…")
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
    app.setApplicationName("onewallet-scanner")
    app.setDesktopFileName("onewallet-scanner")
    app.setWindowIcon(QIcon(str(ROOT / "wallet-scanner.svg")))
    apply_theme(app)
    QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: apply_theme(app))
    window = Window(setup=args.setup)
    window.setWindowIcon(app.windowIcon())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
