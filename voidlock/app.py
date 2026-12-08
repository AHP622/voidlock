"""Main window: frameless shell, sidebar, top bar, page stack, and the application context
(the object pages talk to). UI state only - blocking lives in guard.py."""
import ctypes
import sys
import time
from pathlib import Path
from datetime import date, datetime, timedelta

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QFont, QKeySequence, QLinearGradient, QPainter, QPen, QRadialGradient, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLineEdit, QMainWindow, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import __version__
from . import classes as classtools
from . import messages, rules, sounds, updater
from .core import Scanner, SessionController, UpdateWorker
from . import i18n, intro
from .lan_ui import LanService
from .guard import GuardClient, admin_task_outdated, child_env, emergency_recover, is_protected, persist_protection_async
from .i18n import tr
from .icons import paint_icon
from .overlays import Modal, ToastHost, typed_body
from .mascot import BlockPopup, Confetti
from .pages_a import AppsPage, ClassicOverviewPage, OverviewPage
from .pages_b import AnalyticsPage, SchedulePage, SessionsPage, SettingsPage
from .pages_c import RewardsPage, StudyPage
from .pages_exam import ExamsPage
from .pages_help import HelpPage
from .study import Points, StudyLog
from .store import Store, fmt_clock, read_json, write_json
from .theme import Motion, T, font, qc, system_reduced_motion
from .viz import LockIcon
from .widgets import AA, AC, AnimWidget, Button, HoverTracker, Pill, Stepper, Ticker, Toggle, label, reveal, tween

NAV = [("overview", "Overview", "overview"), ("study", "Study Timer", "stopwatch"),
       ("apps", "Application Control", "apps"), ("sessions", "Study Sessions", "sessions"),
       ("schedule", "Schedule", "schedule"), ("exams", "Exams", "check"), ("rewards", "Rewards", "star"),
       ("analytics", "Analytics", "analytics"), ("settings", "Settings", "settings"),
       ("help", "Help", "book")]


class NavButton(HoverTracker, QAbstractButton):
    def __init__(self, text, icon, tip):
        super().__init__()
        self.setText(text)
        self.icon_name = icon
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedHeight(44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(tip)
        self._on = 0.0
        self._hover = 0.0
        self._kb = False
        self._compact = False
        self.setFont(font(14, QFont.Weight.DemiBold))
        self.toggled.connect(lambda c: self._run("on", self._on, 1.0 if c else 0.0, 260, self._so))

    def focusInEvent(self, e):
        self._kb = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(e)

    def _so(self, v):
        self._on = float(v)
        self.update()

    def set_active(self, a):
        self.blockSignals(True)
        self.setChecked(a)
        self.blockSignals(False)
        self._run("on", self._on, 1.0 if a else 0.0, 260, self._so)

    def set_compact(self, compact):
        self._compact = bool(compact)
        self.update()

    def enterEvent(self, e):
        self.hover_in(120)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hover_out(180)
        super().leaveEvent(e)

    def _set_hover(self, v):
        self._hover = float(v)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(AA)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        o = self._on
        g = QLinearGradient(r.topLeft(), r.topRight())
        g.setColorAt(0, qc(T.cyan, 0.14 * o))
        g.setColorAt(1, qc(T.violet, 0.06 * o))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(T.raised, 0.7 * self._hover * (1 - o)))
        p.drawRoundedRect(r, 11, 11)
        p.setBrush(g)
        p.drawRoundedRect(r, 11, 11)
        if o > 0.01:
            p.setBrush(qc(T.cyan, o))
            h = 18 * o + 4
            bx = self.width() - 3 if self.isRightToLeft() else 0
            p.drawRoundedRect(QRectF(bx, r.center().y() - h / 2, 3, h), 1.5, 1.5)
        col = T.cyan if o > 0.5 else (T.text if self._hover > 0.4 else T.text2)
        rtl = self.isRightToLeft()
        if self._compact:
            paint_icon(p, self.icon_name, QRectF(r.center().x() - 10, r.center().y() - 10, 20, 20), col, 1.8)
            if self.hasFocus() and self._kb:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(qc(T.cyan, 0.5), 1.2))
                p.drawRoundedRect(r, 11, 11)
            return
        paint_icon(p, self.icon_name, QRectF((self.width() - 38) if rtl else 18, r.center().y() - 10, 20, 20), col, 1.8)
        p.setPen(qc(T.text if o > 0.5 or self._hover > 0.4 else T.text2))
        p.setFont(self.font())
        if rtl:
            p.drawText(QRectF(r.left(), r.top(), r.width() - 50, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute, self.text())
        else:
            p.drawText(QRectF(50, r.top(), r.width() - 50, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute, self.text())
        if self.hasFocus() and self._kb:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qc(T.cyan, 0.5), 1.2))
            p.drawRoundedRect(r, 11, 11)


class StatusPill(AnimWidget):
    def __init__(self):
        super().__init__()
        self.title, self.color, self.pulse = "STANDBY", T.text2, False
        self.setFixedHeight(32)
        self.setFont(font(11, QFont.Weight.Bold, spacing=1.6))
        self._t = 0.0
        self.setMinimumWidth(140)

    def set(self, title, color, pulse, tip=""):
        self.title, self.color, self.pulse = tr(title), color, pulse
        self.setToolTip(tip)
        self.ensurePolished()
        self.setFixedWidth(self.fontMetrics().horizontalAdvance(self.title) + 60)
        self.update()

    def on_tick(self, t):
        self._t = t
        if self.pulse and not Motion.reduced:
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(AA)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(qc(self.color, 0.12))
        p.setPen(QPen(qc(self.color, 0.45), 1))
        p.drawRoundedRect(r, 16, 16)
        import math
        rtl = self.isRightToLeft()
        cx, cy = (self.width() - 18) if rtl else 18, r.center().y()
        p.setPen(Qt.PenStyle.NoPen)
        if self.pulse and not Motion.reduced:
            k = (self._t * 0.9) % 1.0
            p.setBrush(qc(self.color, (1 - k) * 0.35))
            p.drawEllipse(QRectF(cx - 4 - 7 * k, cy - 4 - 7 * k, 8 + 14 * k, 8 + 14 * k))
        p.setBrush(qc(self.color))
        p.drawEllipse(QRectF(cx - 4, cy - 4, 8, 8))
        p.setPen(qc(self.color))
        p.setFont(self.font())
        if rtl:
            p.drawText(QRectF(0, 0, r.width() - 32, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute, self.title)
        else:
            p.drawText(QRectF(32, 0, r.width() - 32, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute, self.title)


class WinButton(Button):
    """Window control with a red hover for close."""

    def __init__(self, icon, tip, close=False):
        super().__init__("", "icon", icon, tip, square=38)
        self.close_style = close

    def paintEvent(self, e):
        if self.close_style and self._hover > 0.02:
            p = QPainter(self)
            p.setRenderHint(AA)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qc(T.red, 0.85 * self._hover))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(3, 3, -3, -3), 9, 9)
            paint_icon(p, self.icon_name, QRectF(self.rect()).adjusted(9, 9, -9, -9), "#FFFFFF", 1.9)
            return
        super().paintEvent(e)


class TopBar(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setFixedHeight(76)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(28, 12, 14, 8)
        lay.setSpacing(14)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = label("Overview", 23, QFont.Weight.DemiBold)
        self.sub = label("", 12, color=T.text3)
        col.addWidget(self.title)
        col.addWidget(self.sub)
        lay.addLayout(col, 1)
        self.title.setMinimumWidth(260)
        self.class_pill = Pill("", T.violet, px=11)          # next class / class running now (hidden without classes)
        self.class_pill.setVisible(False)
        lay.addWidget(self.class_pill)
        self.clock = label("", 12, color=T.text2, mono=True)
        lay.addWidget(self.clock)
        self.pill = StatusPill()
        lay.addWidget(self.pill)
        lay.addSpacing(6)
        self.b_min = WinButton("min", "Minimize")
        self.b_max = WinButton("max", "Maximize")
        self.b_close = WinButton("close", "Close", True)
        for b in (self.b_min, self.b_max, self.b_close):
            lay.addWidget(b)
        self.b_min.clicked.connect(win.showMinimized)
        self.b_max.clicked.connect(win.toggle_max)
        self.b_close.clicked.connect(win.close)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.childAt(e.position().toPoint()) in (None, self.title, self.sub, self.clock):
            h = self.win.windowHandle()
            if h:
                h.startSystemMove()
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.win.toggle_max()


class Sidebar(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.mode = "auto"
        self._compact = False
        self.setFixedWidth(240)
        lay = QVBoxLayout(self)
        self.lay = lay
        lay.setContentsMargins(14, 18, 14, 16)
        lay.setSpacing(4)
        brand = QHBoxLayout()
        brand.setContentsMargins(4, 0, 0, 0)
        brand.setSpacing(10)
        self.logo = LockIcon(38)
        self.logo.set_locked(True, T.cyan)
        brand.addWidget(self.logo)
        bc = QVBoxLayout()
        bc.setSpacing(0)
        bc.addWidget(label("VOIDLOCK", 17, QFont.Weight.Bold, T.text, spacing=3.2))
        bc.addWidget(label("FOCUS GUARD", 9, QFont.Weight.DemiBold, T.cyan, spacing=2.6))
        self.brand_copy = QWidget()
        self.brand_copy.setLayout(bc)
        brand.addWidget(self.brand_copy)
        self.layout_toggle = Button("", "icon", self._toggle_icon(False), "Sidebar: automatic", square=34)
        self.layout_toggle.clicked.connect(self.cycle_mode)
        brand.addWidget(self.layout_toggle)
        lay.addLayout(brand)
        lay.addSpacing(10)
        self.buttons = {}
        for i, (key, text, icon) in enumerate(NAV):
            b = NavButton(text, icon, f"{tr(text)}  (Ctrl+{i + 1})")
            b.clicked.connect(lambda _=False, k=key: win.goto(k))
            lay.addWidget(b)
            self.buttons[key] = b
        lay.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("sidecard")
        self.card.setStyleSheet(f"QFrame#sidecard{{background:{T.panel2}; border:1px solid {T.border}; border-radius:14px;}}")
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(2)
        self.m_state = label("STANDBY", 11, QFont.Weight.Bold, T.text2, spacing=2)
        self.m_time = label("No active session", 13, QFont.Weight.DemiBold, mono=True)
        cl.addWidget(self.m_state)
        cl.addWidget(self.m_time)
        lay.addWidget(self.card)
        self.version_label = label(f"v{__version__}  ·  {intro.SIGNATURE}", 10, color=T.text3, align=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.version_label, 0, Qt.AlignmentFlag.AlignHCenter)

    @staticmethod
    def _toggle_icon(compact):
        """The arrow points to the edge the sidebar collapses into: left in English, right in Persian (sidebar on the
        right). When the sidebar is compact it points back into the page."""
        to_left = not compact
        if i18n.is_fa():
            to_left = not to_left
        return "chev-l" if to_left else "chev-r"

    def cycle_mode(self):
        self.mode = {"auto": "collapsed", "collapsed": "expanded", "expanded": "auto"}[self.mode]
        self.win.store.settings["sidebar_mode"] = self.mode
        self.win.store.save_settings()
        self.win._apply_sidebar_mode()

    def set_compact(self, compact):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self.setFixedWidth(76 if compact else 240)
        self.lay.setContentsMargins(7 if compact else 14, 18, 7 if compact else 14, 16)
        self.brand_copy.setVisible(not compact)
        self.logo.setVisible(not compact)
        self.layout_toggle.set_icon(self._toggle_icon(compact))
        self.layout_toggle.setToolTip({"auto": "Sidebar: automatic (click to compact)",
                                       "collapsed": "Sidebar: compact (click to expand)",
                                       "expanded": "Sidebar: expanded (click for automatic)"}[self.mode])
        self.card.setVisible(not compact)
        self.version_label.setText(f"v{__version__}\n{intro.SIGNATURE}" if compact else f"v{__version__}  ·  {intro.SIGNATURE}")
        for button in self.buttons.values():
            button.set_compact(compact)

    def set_active(self, key):
        for k, b in self.buttons.items():
            b.set_active(k == key)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), qc(T.panel, 0.55))
        p.setPen(QPen(qc(T.border), 1))
        bx = 0 if self.isRightToLeft() else self.width() - 1
        p.drawLine(bx, 0, bx, self.height())


class FadeStack(QStackedWidget):
    """Switches pages. The page itself does not fade as a whole - its cards fade in one after another (Page.stagger),
    which is calmer than two animations running over each other."""

    def show_index(self, i, animate=True):
        if i != self.currentIndex():
            self.setCurrentIndex(i)


class Root(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), qc(T.bg))
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, qc(T.cyan, 0.04))
        g.setColorAt(0.5, qc(T.bg, 0))
        g.setColorAt(1, qc(T.violet, 0.06))
        p.fillRect(self.rect(), g)
        if not T.light:                               # two soft glows (top-left accent, top-right violet) behind every page
            from .dashkit import mix
            w, h = self.width(), self.height()
            blue = mix(T.cyan, "#2563EB", 0.55)
            g1 = QRadialGradient(QPointF(w * 0.22, -h * 0.05), w * 0.62)
            g1.setColorAt(0, qc(blue, 0.27))
            g1.setColorAt(0.5, qc(blue, 0.09))
            g1.setColorAt(1, qc(blue, 0.0))
            p.fillRect(self.rect(), g1)
            g2 = QRadialGradient(QPointF(w * 1.0, h * 0.10), w * 0.5)
            g2.setColorAt(0, qc(T.violet, 0.17))
            g2.setColorAt(1, qc(T.violet, 0.0))
            p.fillRect(self.rect(), g2)
            g3 = QRadialGradient(QPointF(w * 0.05, h * 1.05), w * 0.45)       # a faint third glow low on the opposite side
            g3.setColorAt(0, qc(T.cyan, 0.07))
            g3.setColorAt(1, qc(T.cyan, 0.0))
            p.fillRect(self.rect(), g3)
        if not self.window().isMaximized():
            p.setPen(QPen(qc(T.border_hi), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))


class MainWindow(QMainWindow):
    """Also serves as the context object handed to every page."""

    def __init__(self, store: Store, guard: GuardClient):
        super().__init__()
        self.setWindowTitle("VOIDLOCK")
        # (Qt adds no default hints to a frameless window, so ask for them: they become the WS_MINIMIZEBOX / WS_MAXIMIZEBOX /
        # WS_SYSMENU bits that Windows needs to minimize on a taskbar click and to offer the Snap Layouts flyout.)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window | Qt.WindowType.WindowMinimizeButtonHint
                            | Qt.WindowType.WindowMaximizeButtonHint | Qt.WindowType.WindowSystemMenuHint)
        self.resize(1280, 800)
        self.setMinimumSize(1040, 680)
        self.store, self.guard = store, guard
        self.session = SessionController(store, guard)
        self.study = StudyLog(store)
        self.study.restore()
        self.points = Points(store)
        self.lan = LanService(self)
        self._last_event_t = time.time()
        self._popups = []
        self._last_hb = 0.0
        self._last_sched = 0.0
        self._last_exam = 0.0
        self._last_points = 0.0
        self.running, self.scan_ready, self.scan_error = set(), False, None
        s = store.settings
        self.plan = {"minutes": s["default_minutes"], "subject": s.get("last_subject", ""), "strict": s["strict_default"]}
        self.apply_motion()
        self._sched_busy = False
        self._touring = self._intro_busy = self._tip_open = False
        self._first = True
        self.update_info, self._upd_worker, self.update_status = None, None, ""
        self._dl_worker, self._retired = None, []          # (finished threads are kept: see _launch)
        self.update_progress = None                        # 0-100 while downloading, 100 when a verified file waits
        self.update_ready = None                           # path of the verified download waiting to be installed
        self._downloading = self._asking_update = self._ask_on_show = self._upd_applying = False
        self._auto_retries = 0

        self.root = Root()
        self.setCentralWidget(self.root)
        outer = QHBoxLayout(self.root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        self.shell = QWidget()
        outer.addWidget(self.shell)
        sl = QHBoxLayout(self.shell)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self.sidebar = Sidebar(self)
        self.sidebar.mode = self.store.settings.get("sidebar_mode", "auto")
        sl.addWidget(self.sidebar)
        self._apply_sidebar_mode()
        right = QVBoxLayout()
        right.setSpacing(0)
        sl.addLayout(right, 1)
        self.topbar = TopBar(self)
        right.addWidget(self.topbar)
        self.stack = FadeStack()
        right.addWidget(self.stack, 1)
        self.pages = {}
        for key, cls in (("overview", OverviewPage), ("study", StudyPage), ("apps", AppsPage),
                         ("sessions", SessionsPage), ("schedule", SchedulePage), ("exams", ExamsPage), ("rewards", RewardsPage),
                         ("analytics", AnalyticsPage), ("settings", SettingsPage),
                         ("help", HelpPage)):
            try:
                pg = cls(self)
            except Exception as e:                 # the new dashboard must never keep the program from starting
                if key != "overview":
                    raise
                print("Overview dashboard failed, using the classic page:", e, file=sys.stderr)
                pg = ClassicOverviewPage(self)
            self.pages[key] = pg
            self.stack.addWidget(pg)
        self.keys = list(self.pages)
        self.toasts = ToastHost(self.root)
        self.confetti = Confetti(self.root)
        self.session.notify.connect(self.toast)
        self.session.changed.connect(self._on_changed)
        self.session.finished.connect(self._on_finished)
        self.lan.apply()                                  # the Wi-Fi sync server, if it is switched on

        for i, k in enumerate(self.keys):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=k: self.goto(k))
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._find)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._toggle_run)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._toggle_run)

        self.scanner = Scanner()
        self.scanner.scanned.connect(self._scanned)
        self.scanner.failed.connect(self._scan_failed)
        self.scanner.start()
        self._quitting = False
        self.tray = None
        self._setup_tray()
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._second)
        self.tick.start(1000)
        from .mascot import set_style
        set_style(self.store.settings.get("female_mascot", False))
        self.goto("overview", animate=False)
        self._second()
        QTimer.singleShot(7000, lambda: self.check_updates(False, startup=True))
        self._upd_timer = QTimer(self)                # then again every few hours while the program stays open
        self._upd_timer.timeout.connect(lambda: self.check_updates(False))
        self._upd_timer.start(30 * 60 * 1000)
        self._ready_timer = QTimer(self)              # "an update is downloaded: install now or later?" reminders
        self._ready_timer.timeout.connect(self._update_tick)
        self._ready_timer.start(60 * 1000)
        QTimer.singleShot(9000, self._check_admin_task)
        if (self.store.active_locks() or self.store.windows or self.store.settings.get("play_tracking", True)
                or any(c.get("enabled", True) for c in self.store.classes)):
            QTimer.singleShot(2500, lambda: persist_protection_async(True, self.store))   # exe may have moved/rebuilt
        QTimer.singleShot(1500, self._repair_subjects)
        QTimer.singleShot(20000, self.guard.ensure)      # swaps a guard that still runs older code after an update
        QTimer.singleShot(3500, self.process_points)
        QTimer.singleShot(1800, self._intro_start)        # welcome + tour (new install) or What's new (after an update)

    # ------------------------------------------------------------ window chrome
    def toggle_max(self):
        if self.isMaximized():
            self.showNormal()
            self.topbar.b_max.set_icon("max")
        else:
            self.showMaximized()
            self.topbar.b_max.set_icon("restore")

    def showEvent(self, e):
        super().showEvent(e)
        self._ensure_window_style()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange and hasattr(self, "topbar"):
            self.topbar.b_max.set_icon("restore" if self.isMaximized() else "max")

    def _chrome_log(self, key, text):
        """A small diagnostic file (chrome.log in the data folder) about how Windows treats this window: each kind of event
        is written once. It tells whether the maximize button is really answered as HTMAXBUTTON and whether Windows reacts."""
        seen = self.__dict__.setdefault("_chrome_seen", set())
        if key in seen:
            return
        seen.add(key)
        try:
            path = self.store.home / "chrome.log"
            if path.exists() and path.stat().st_size > 64000:
                path.write_text("", encoding="utf-8")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
        except OSError:
            pass

    def _ensure_window_style(self):
        """Belt and braces for the window flags above: make sure the three style bits are really set (Windows only)."""
        if sys.platform != "win32":
            return
        try:
            import ctypes.wintypes as wt
            u32 = ctypes.windll.user32
            get, put = u32.GetWindowLongPtrW, u32.SetWindowLongPtrW
            get.restype, get.argtypes = ctypes.c_ssize_t, [wt.HWND, ctypes.c_int]
            put.restype, put.argtypes = ctypes.c_ssize_t, [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
            hwnd = wt.HWND(int(self.winId()))
            style = get(hwnd, -16)                                              # GWL_STYLE
            want = style | 0x00020000 | 0x00010000 | 0x00080000                 # MINIMIZEBOX | MAXIMIZEBOX | SYSMENU
            if want != style:
                put(hwnd, -16, want)
                u32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # no size/move/z/activate, frame changed
            now = get(hwnd, -16)
            ver = getattr(sys, "getwindowsversion", lambda: None)()
            self._chrome_log("style", f"v{__version__} Windows build {getattr(ver, 'build', '?')}; style before={style:#010x} after={now:#010x} "
                                      f"(minimize box {bool(now & 0x20000)}, maximize box {bool(now & 0x10000)}, sysmenu {bool(now & 0x80000)}, "
                                      f"thickframe {bool(now & 0x40000)}, caption {bool(now & 0xC00000 == 0xC00000)}); pixel ratio {self.devicePixelRatioF()}")
        except Exception as e:
            self._chrome_log("style-error", f"could not set the window style: {e!r}")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_sidebar_mode()
        if hasattr(self, "toasts"):
            self.toasts.setGeometry(self.root.rect())
            self.confetti.setGeometry(self.root.rect())

    def _apply_sidebar_mode(self):
        if not hasattr(self, "sidebar"):
            return
        mode = self.sidebar.mode
        compact = mode == "collapsed" or (mode == "auto" and self.width() < 1180)
        self.sidebar.set_compact(compact)
        self.sidebar.layout_toggle.setToolTip({"auto": "Sidebar: automatic (click to compact)",
                                               "collapsed": "Sidebar: compact (click to expand)",
                                               "expanded": "Sidebar: expanded (click for automatic)"}[mode])

    def nativeEvent(self, eventType, message):
        """Windows only. (1) The maximize button answers WM_NCHITTEST with HTMAXBUTTON, which is what makes Windows 11 show
        the Snap Layouts flyout when the mouse rests on it (other programs get that for free from their caption bar).
        Windows then owns the mouse over that button, so its hover / press / click are forwarded to the Qt button here.
        (2) Edge resizing for the frameless window."""
        if sys.platform == "win32" and eventType == b"windows_generic_MSG":
            try:
                import ctypes.wintypes as wt
                msg = wt.MSG.from_address(int(message))
                m = msg.message
                if m in (0x0084, 0x00A0, 0x00A1, 0x00A2, 0x02A2):               # NCHITTEST, NCMOUSEMOVE, NCLBUTTONDOWN / UP, NCMOUSELEAVE
                    r = self._chrome_message(msg, m)
                    if r is not None:
                        return r
            except Exception as e:
                import traceback
                self._chrome_log("native-" + type(e).__name__, "error in nativeEvent: " + traceback.format_exc().replace("\n", " | "))
        return super().nativeEvent(eventType, message)

    def _over_max_button(self, x, y):
        b = getattr(self.topbar, "b_max", None) if hasattr(self, "topbar") else None
        if b is None or not b.isVisible():
            return False
        dpr = self.devicePixelRatioF()
        return b.rect().contains(b.mapFromGlobal(QPoint(int(x / dpr), int(y / dpr))))

    def _chrome_message(self, msg, m):
        HTMAXBUTTON = 9
        b_max = self.topbar.b_max
        if m == 0x0084:                                                          # WM_NCHITTEST
            x = ctypes.c_short(msg.lParam & 0xFFFF).value
            y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
            if self._over_max_button(x, y):
                g = b_max.mapToGlobal(QPoint(0, 0))
                self._chrome_log("hit", f"the pointer ({x},{y}) is over the maximize button -> answered HTMAXBUTTON; button at "
                                        f"({g.x()},{g.y()}) size {b_max.width()}x{b_max.height()}, pixel ratio {self.devicePixelRatioF()}")
                return True, HTMAXBUTTON
            if self.isMaximized():
                return None
            dpr = self.devicePixelRatioF()
            pt = self.mapFromGlobal(QPoint(int(x / dpr), int(y / dpr)))
            mg, w, h = 7, self.width(), self.height()
            left, right, top, bot = pt.x() < mg, pt.x() > w - mg, pt.y() < mg, pt.y() > h - mg
            code = None
            if top and left: code = 13
            elif top and right: code = 14
            elif bot and left: code = 16
            elif bot and right: code = 17
            elif left: code = 10
            elif right: code = 11
            elif top: code = 12
            elif bot: code = 15
            return (True, code) if code else None
        on_button = msg.wParam == HTMAXBUTTON
        if m == 0x02A2 or (m == 0x00A0 and not on_button):                       # WM_NCMOUSELEAVE / moved off the button
            b_max.nc_hover(False)
            return None
        if m == 0x00A0:                                                          # WM_NCMOUSEMOVE over the button
            self._chrome_log("ncmove", "Windows reports the pointer on the maximize button (WM_NCMOUSEMOVE with HTMAXBUTTON)")
            b_max.nc_hover(True)
            return None
        if m == 0x00A1 and on_button:                                            # WM_NCLBUTTONDOWN: we handle the click ourselves
            self._chrome_log("ncdown", "click on the maximize button reached the program (WM_NCLBUTTONDOWN)")
            self._max_pressed = True
            b_max.nc_press(True)
            return True, 0
        if m == 0x00A2 and getattr(self, "_max_pressed", False):                 # WM_NCLBUTTONUP (maybe after leaving the button)
            self._max_pressed = False
            b_max.nc_press(False)
            if on_button:
                self.toggle_max()
            return True, 0
        return None

    # ------------------------------------------------------------ tray
    def _setup_tray(self):
        """An icon next to the clock. The window's close button then only hides the window (setting), so reminders and
        checks keep working; the menu has Open / Start session / Pause / Quit."""
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
        except Exception:
            return
        t = QSystemTrayIcon(QApplication.windowIcon(), self)
        menu = QMenu()
        self._tray_menu = menu
        self.act_open = QAction(i18n.tr("Open VOIDLOCK"), menu)
        self.act_class = QAction("", menu)
        self.act_class.setEnabled(False)
        self.act_start = QAction(i18n.tr("Start focus session"), menu)
        self.act_pause = QAction(i18n.tr("Pause"), menu)
        self.act_quit = QAction(i18n.tr("Quit VOIDLOCK"), menu)
        for a in (self.act_open, self.act_class, None, self.act_start, self.act_pause, None, self.act_quit):
            menu.addSeparator() if a is None else menu.addAction(a)
        self.act_open.triggered.connect(self.bring_to_front)
        self.act_start.triggered.connect(self._tray_start)
        self.act_pause.triggered.connect(self._toggle_run)
        self.act_quit.triggered.connect(self.quit_app)
        menu.aboutToShow.connect(self._refresh_tray_menu)
        t.setContextMenu(menu)
        t.activated.connect(lambda r: self.bring_to_front() if r in (QSystemTrayIcon.ActivationReason.Trigger,
                                                                      QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        t.setToolTip("VOIDLOCK")
        t.show()
        self.tray = t

    def _refresh_tray_menu(self):
        s = self.session
        st = self.class_status()
        self.act_class.setText(st[0] if st else i18n.tr("No classes planned"))
        self.act_class.setVisible(True)
        self.act_start.setEnabled(not s.active and s.state in ("idle", "completed"))
        self.act_pause.setVisible(s.active)
        self.act_pause.setEnabled(s.active and not (s.strict and s.state == "running"))
        self.act_pause.setText(i18n.tr("Resume") if s.state == "paused" else i18n.tr("Pause"))

    def _tray_start(self):
        if self.session.active:
            return
        self.session.dismiss()
        self.quick_start_default()

    def _update_tray_tip(self):
        if not self.tray:
            return
        s = self.session
        if s.active:
            line = i18n.tr("Focus session") + " · " + i18n.digits(fmt_clock(s.remaining))
        else:
            st = self.class_status()
            line = st[0] if st else i18n.tr("Standby")
        self.tray.setToolTip(f"VOIDLOCK\n{line}")

    def bring_to_front(self):
        """Show the window again (from the tray, or when a second copy of the program is started)."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(900, self._update_tick)       # a downloaded update may be waiting for an answer

    def quit_app(self):
        self._quitting = True
        self.lan.stop()
        self.close()                       # (closeEvent asks first when a session is running, and resets the flag on "no")

    def closeEvent(self, e):
        if self.tray is not None and self.store.settings.get("close_to_tray", True) and not self._quitting:
            e.ignore()
            self.hide()
            if not self.store.settings.get("tray_hint_shown"):
                self.store.settings["tray_hint_shown"] = True
                self.store.save_settings()
                self.tray.showMessage("VOIDLOCK", i18n.tr("Still running in the tray. Click the icon to open it, right-click to quit."),
                                      self.tray.MessageIcon.Information, 6000)
            return
        if self.session.active:
            ok = self.confirm("Close VOIDLOCK?", "Your session keeps running: the guard process continues blocking "
                              "in the background until the timer ends. Reopen VOIDLOCK any time to manage it.",
                              "Close window", False, "info")
            if not ok:
                self._quitting = False
                e.ignore()
                return
        self.study.heartbeat()
        self.scanner.stop()
        self.store.snapshot("exit")
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(e)
        QTimer.singleShot(0, QApplication.quit)       # (quit-on-last-window is off so a hidden window does not end the program)

    # ------------------------------------------------------------ navigation
    def goto(self, key, animate=True):
        i = self.keys.index(key)
        pg = self.pages[key]
        self.topbar.title.setText(pg.title)
        self.topbar.sub.setText(pg.subtitle)
        self.sidebar.set_active(key)
        pg.on_show()
        self.stack.show_index(i)
        self._first = False
        if not self._touring:
            QTimer.singleShot(500, lambda k=key: self._maybe_tip(k))

    def current_key(self):
        return self.keys[self.stack.currentIndex()]

    # ------------------------------------------------------------ first-run help (texts: intro.py)
    def _bullets(self, points, signature=False, wish=None):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(8)
        for p in points:
            lay.addWidget(label("•  " + p, 13, color=T.text2, wrap=True))
        if wish:
            lay.addWidget(label(wish, 13, QFont.Weight.DemiBold, T.text, wrap=True))
        if signature:
            sg = label(intro.SIGNATURE, 13, QFont.Weight.Bold, T.cyan, spacing=3.0)
            sg.setAlignment(Qt.AlignmentFlag.AlignRight)
            lay.addWidget(sg)
        return w

    def _modal_open(self):
        return any(isinstance(c, Modal) and c.isVisible() for c in self.root.children())

    def _intro_start(self):
        if self._asking_update:                          # the update question is open: show the news / tour a bit later
            return QTimer.singleShot(5000, self._intro_start)
        s = self.store.settings
        try:
            if intro.is_new_user(self.store, self.study):
                s["intro_done"], s["tips_enabled"], s["intro_version"] = True, True, __version__
                s["tips_seen"] = []
                self.store.save_settings()
                self.show_welcome()
                return
            if not s.get("intro_done"):                 # someone who already used the program: the news, no tips
                s["intro_done"], s["tips_enabled"] = True, False
            if s.get("intro_version") != __version__:
                s["intro_version"] = __version__
                self.store.save_settings()
                self.show_whats_new()
            else:
                self.store.save_settings()
        except Exception as e:                           # help must never get in the way
            print("intro:", e, file=sys.stderr)

    def show_welcome(self):
        self._intro_busy = True
        try:
            text, wish = intro.welcome_text()
            m = self.new_modal().build(intro.t("welcome"), text, self._bullets([], True, wish), intro.t("tour"), intro.t("skip"),
                                       icon="star", width=520)
            go = m.exec_modal()
        finally:
            self._intro_busy = False
        if go:
            self.run_tour()

    def run_tour(self, *_):
        s = self.store.settings
        icons = {k: ic for k, _t, ic in NAV}
        self._touring = True
        n = len(intro.ORDER)
        try:
            for i, key in enumerate(intro.ORDER):
                self.goto(key, animate=False)
                title, pts = intro.tab(key)
                last = i == n - 1
                m = self.new_modal().build(title, intro.t("step", i=i + 1, n=n), self._bullets(pts), intro.t("done" if last else "next"),
                                           "" if last else intro.t("skip_tour"), icon=icons.get(key, "info"), width=540)
                if not m.exec_modal() or last:
                    break
        finally:
            self._touring = False
        s["tips_enabled"], s["tips_seen"] = True, list(intro.ORDER)       # the tour covered every tab
        self.store.save_settings()
        self.goto("overview")

    def _maybe_tip(self, key):
        s = self.store.settings
        if (self._touring or self._intro_busy or self._tip_open or not s.get("tips_enabled", False)
                or key in s.get("tips_seen", []) or self.current_key() != key or self._modal_open()):
            return
        data = intro.tab(key)
        if not data:
            return
        self._tip_open = True
        try:
            s.setdefault("tips_seen", []).append(key)
            self.store.save_settings()
            icons = {k: ic for k, _t, ic in NAV}
            m = self.new_modal().build(data[0], None, self._bullets(data[1]), intro.t("got_it"), intro.t("tips_off"),
                                       icon=icons.get(key, "info"), width=500)
            if not m.exec_modal():
                s["tips_enabled"] = False
                self.store.save_settings()
        finally:
            self._tip_open = False

    def show_whats_new(self, *_):
        m = self.new_modal().build(intro.t("news", v=__version__), None, self._bullets(intro.news_for(__version__), True),
                                   intro.t("ok"), "", icon="star", width=540)
        m.exec_modal()

    def _find(self):
        self.goto("apps")
        QTimer.singleShot(60, self.pages["apps"].focus_search)

    def _toggle_run(self):
        s = self.session
        if s.state == "running":
            s.pause() or self.toast("Strict mode: pause is disabled.", "warn")
        elif s.state == "paused":
            s.resume()
        elif s.state in ("idle", "completed"):
            s.dismiss()
            self.quick_start_default()

    # ------------------------------------------------------------ periodic
    def _second(self):
        self.store.refresh_locks()
        self.store.refresh_windows()
        self.session.tick()
        now = time.time()
        if now - self._last_hb > 2:
            self._last_hb = now
            # visible=False when minimised or hidden: the guard then shows its own box so the message is not lost
            write_json(self.store.p_ui_alive, {"t": now, "visible": bool((self.isVisible() and not self.isMinimized()) or self.tray)})
            if self.study.active() and int(now) % 10 < 2:
                self.study.heartbeat(now)
        self._poll_events()
        if now - self._last_points > 3600:
            self._last_points = now
            self.process_points()
        if self.current_key() in ("study", "rewards"):
            self.pages[self.current_key()].refresh()
        if self.study.active():
            self._check_goal()
        now = datetime.now()
        self.topbar.clock.setText(i18n.fmt_clock_line(now))
        self._check_classes(now)
        if time.monotonic() - self._last_exam >= 60:
            self._last_exam = time.monotonic()
            self._check_exams(now)
        self.update_class_pill(now)
        if self.tray and now.second % 10 == 0:
            self._update_tray_tip()
        if self.current_key() == "schedule" and now.second == 0:
            self.pages["schedule"].refresh()               # "in 25m" / NOW / DONE stay current
        # (a QTimer drifts: "second % 15 == 0" could be skipped several times in a row)
        if time.monotonic() - self._last_sched >= 15 or self._first:
            self._last_sched = time.monotonic()
            self._check_schedule(now)

    def _on_changed(self):
        prot = self.session.protection()
        pulse = prot["level"] in ("enforcing", "starting", "locks", "hours")
        self.topbar.pill.set(prot["title"], prot["color"], pulse, prot["detail"])
        sb = self.sidebar
        sb.m_state.setText(prot["title"])
        sb.m_state.setStyleSheet(f"color:{prot['color']}; background:transparent;")
        sb.m_time.setText(fmt_clock(self.session.remaining) if self.session.active else "No active session")
        sb.logo.set_locked(prot["locked"], prot["color"] if prot["locked"] else T.text3)
        if self.current_key() == "apps":
            self.pages["apps"].refresh()

    def _on_finished(self, rec):
        st = rec["status"]
        if st == "completed":
            self.toast(f"Session complete · {rec['planned_min']} min of focus saved.", "success")
            self.celebrate("done")
        if self.current_key() == "analytics":
            self.pages["analytics"].refresh()

    def _scanned(self, names):
        self.running = names
        self.scan_ready = True
        self.scan_error = None
        if self.current_key() == "apps":
            self.pages["apps"].refresh()

    def _scan_failed(self, msg):
        self.scan_error = msg
        self.scan_ready = True
        if self.current_key() == "apps":
            self.pages["apps"].refresh()

    # ------------------------------------------------------------ services for pages
    def toast(self, text, kind="info"):
        self.toasts.push(text, kind)

    def new_modal(self):
        return Modal(self.root, self.shell)

    def confirm(self, title, message, confirm="Confirm", danger=False, icon=None):
        m = self.new_modal().build(title, message, None, confirm, "Cancel", danger, icon=icon or "info")
        return m.exec_modal()

    def apply_motion(self):
        mode = self.store.settings.get("reduce_motion", "auto")
        Motion.reduced = system_reduced_motion() if mode == "auto" else mode == "on"
        Ticker.get().refresh()

    def settings_changed(self):
        self.pages["overview"].refresh()
        if self.current_key() in ("analytics", "schedule", "settings"):
            self.pages[self.current_key()].refresh()
        self._on_changed()

    def presets_changed(self):
        self.pages["overview"].build_tiles()

    def reload_after_reset(self):
        s = self.store.settings
        self.plan.update({"minutes": s["default_minutes"], "subject": "", "strict": s["strict_default"]})
        self.apply_motion()
        self.pages["apps"].build_rows()
        self.pages["overview"].build_tiles()
        for pg in self.pages.values():
            pg.refresh()
        self.toast("All data was reset to defaults.", "info")

    def start_session(self, minutes, subject="", strict=False, counted=False):
        s = self.session
        if s.active:
            self.toast("A session is already in progress.", "warn")
            return False
        if not self.store.enabled_apps():
            if not self.confirm("No block rules enabled", "No application is set to be blocked, so this would only "
                                "be a timer. Start anyway?", "Start timer only", False, "warn"):
                return False
        if strict and not self.confirm("Start in strict mode?", "You will not be able to pause or end this session. "
                                       "Only the Emergency unlock (typed phrase + cooldown) can stop it early.",
                                       "Start strict session", True, "lock"):
            return False
        if s.state == "completed":
            s.dismiss()
        ok = s.start(minutes, subject, strict, not counted)      # the stored flag is "selftest" = NOT counted as study time
        if ok:
            self.toast(f"Focus session started · {minutes} min", "success")
        return ok

    def quick_start_default(self):
        p = self.plan
        self.start_session(p["minutes"], p["subject"], p["strict"])

    def quick_start_preset(self, pr):
        if self.session.active:
            return self.toast("A session is already in progress.", "warn")
        self.start_session(pr["minutes"], self.plan.get("subject", ""), bool(pr.get("strict")))

    def custom_start_flow(self):
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        subj = QLineEdit(self.plan.get("subject", ""))
        subj.setPlaceholderText("Subject (optional)")
        subj.setMaxLength(40)
        lay.addWidget(subj)
        r = QHBoxLayout()
        r.addWidget(label("Duration", 13, QFont.Weight.DemiBold), 1)
        dur = Stepper(self.plan["minutes"], 1, 480, 1, " min")
        r.addWidget(dur)
        lay.addLayout(r)
        r2 = QHBoxLayout()
        r2.addWidget(label("Strict mode", 13, QFont.Weight.DemiBold), 1)
        strict = Toggle(self.plan["strict"])
        r2.addWidget(strict)
        lay.addLayout(r2)
        r3 = QHBoxLayout()
        r3.addWidget(label("Count this session in study time", 13, QFont.Weight.DemiBold), 1)
        counted = Toggle(False)                  # off by default: a focus session is not study hours unless the student says so
        r3.addWidget(counted)
        lay.addLayout(r3)
        m = self.new_modal().build("Custom session", None, body, "Start", icon="sessions")
        if m.exec_modal():
            self.plan.update({"minutes": dur.value(), "subject": subj.text().strip(), "strict": strict.isChecked()})
            self.start_session(dur.value(), subj.text().strip(), strict.isChecked(), counted.isChecked())

    def end_flow(self):
        if self.session.strict:
            return self.toast("Strict mode: use Emergency unlock to stop early.", "warn")
        if self.confirm("End this session?", "Blocking stops immediately. The focus time so far is saved.",
                        "End session", True, "stop"):
            self.session.end("ended")
            self.toast("Session ended. Blocking stopped.", "info")

    PHRASES_FA = {"UNLOCK": "باز کن", "RELEASE": "رها کن"}

    def _typed_modal(self, title, message, confirm, phrase="UNLOCK", cooldown=None, icon="shield-check"):
        cool = int(self.store.settings.get("emergency_cooldown", 30)) if cooldown is None else int(cooldown)
        fa = self.PHRASES_FA.get(phrase, phrase)
        shown = fa if i18n.is_fa() else phrase
        holder = {}
        prompt = tr(f"Type {phrase} to confirm") if not i18n.is_fa() else f"برای تأیید «{fa}» (یا {phrase}) را تایپ کنید"
        body = typed_body(prompt, shown, lambda: holder["m"].revalidate())
        ok = lambda: body.edit.text().strip().upper() == phrase or body.edit.text().strip() == fa
        m = self.new_modal().build(title, message, body, confirm, "Keep focusing", True,
                                  validator=ok, cooldown=cool, icon=icon)
        holder["m"] = m
        return m.exec_modal()

    def _emergency_modal(self, title, message, confirm):
        return self._typed_modal(title, message, confirm, "UNLOCK")

    def emergency_flow(self):
        if not self.session.active:
            return
        if self._emergency_modal("Emergency unlock", "This stops blocking right away and is recorded in your history "
                                 "as an emergency stop. Take a breath first - the button unlocks after a short wait.",
                                 "Unlock now"):
            self.session.emergency()
            self.toast("Emergency unlock complete. Nothing is blocked now.", "warn")

    def recovery_flow(self):
        if self._emergency_modal("Run recovery", "Clears the session state and stops the guard process. Use this if "
                                 "something is stuck or blocking incorrectly.", "Run recovery"):
            if self.session.active:
                self.session.emergency()
            else:
                emergency_recover(self.store)
            self.toast("Recovery done. Guard stopped and session cleared.", "success")

    def restart_guard(self):
        self.guard.stop()
        self.guard.attempts = 0
        self.guard.launched_at = 0
        time.sleep(0.3)
        self.guard.ensure()
        if self.guard.launch_error:
            self.toast("Could not start guard: " + self.guard.launch_error, "error")
        else:
            self.toast("Restarting the enforcement guard…", "info")

    def _check_admin_task(self):
        """The administrator task is only changeable with administrator rights, so an old one (wrong program path, or the
        pre-1.4 settings that stop it from starting on battery) needs one confirmation to be refreshed."""
        if not admin_task_outdated(self.store) or getattr(self, "_admin_asked", False):
            return
        self._admin_asked = True
        if self.confirm("Refresh the administrator guard?",
                        "The administrator guard was set up by an older version. It must be refreshed once so it also starts "
                        "when the laptop is on battery. Windows will ask for permission.", "Refresh", False, "shield-check"):
            ok, msg = self.guard.install_admin()
            self.toast("Refreshing… accept the Windows prompt." if ok else (msg or "Could not start the elevated setup."),
                       "info" if ok else "error")

    def elevate_guard(self):
        ok, msg = self.guard.start_elevated()
        self.toast("Requested administrator guard." if ok else msg, "info" if ok else "warn")

    # ------------------------------------------------------------ joy: sounds, confetti, popups, points
    def play_sound(self, kind):
        sounds.play(kind, self.store.settings.get("sound", "soft"))

    def celebrate(self, kind="reward"):
        self.confetti.burst()
        self.play_sound("reward" if kind == "reward" else "done")

    def notify_popup(self, title, body, ms=9000):
        """A small always-on-top card (like the 'program closed' one) plus a toast inside the window."""
        try:
            self._popups = [p for p in self._popups if p.isVisible()]
            self._popups.append(BlockPopup(i18n.tr(title), i18n.tr(body), ms))
        except Exception:
            pass
        self.toast(body, "info")

    def _poll_events(self):
        try:
            ev = (read_json(self.store.p_events, {}) or {}).get("list", [])
        except Exception:
            return
        for e in ev:
            if e.get("t", 0) > self._last_event_t:
                self._last_event_t = e["t"]
                title, body = messages.block_message(self.store.settings, e.get("name", ""), e.get("why", "session"))
                self._popups = [p for p in self._popups if p.isVisible()]
                self._popups.append(BlockPopup(title, body))
                if self.current_key() in ("overview", "apps"):
                    self.pages[self.current_key()].refresh()

    def trusted_today(self):
        """Today's date on the guard's internet-corrected clock (the PC clock when offline)."""
        return datetime.fromtimestamp(self.guard.trusted_now()).date()

    def process_points(self):
        res = self.points.process_days(self.trusted_today())
        gained = sum(p for _d, _k, p in res)
        if gained > 0:
            days = sum(1 for _d, k, _p in res if k == "clean")
            self.toast(f"+{gained} focus points for {days} clean day(s)!", "success")
            self.celebrate("reward")
        elif any(k == "played" for _d, k, _p in res):
            self.toast("A day with play: no points for it. Tomorrow is a new chance.", "info")
        if self.current_key() == "rewards":
            self.pages["rewards"].refresh()

    def after_study_change(self):
        self._check_goal()
        if self.current_key() == "overview":
            self.pages["overview"].refresh()

    def _check_goal(self):
        goal = self.store.settings["daily_goal_min"] * 60
        today = date.today().isoformat()
        if self.study.day_sec(date.today()) >= goal and self.store.study.get("goal_hit") != today:
            self.store.study["goal_hit"] = today
            self.store.save_study()
            self.toast("Daily goal reached - amazing work!", "success")
            self.celebrate("done")

    def hours_state(self):
        """Human text about lock hours right now (for the Overview / Schedule), or ''."""
        wins = [w for w in self.store.windows if w.get("enabled", True)]
        if not wins:
            return ""
        now = datetime.now()
        act = rules.active_windows(wins, now)
        if act:
            cats = sorted({c for w in act for c in w.get("categories", [])})
            end = max(rules.window_end(w, now) for w in act)
            return f"Lock hours: {', '.join(i18n.tr(c) for c in cats)} locked until {i18n.fmt_when(end)}"
        nxt = rules.next_change(wins, now)
        return f"Play time: lock hours start {i18n.fmt_when(nxt)}" if nxt else "Play time: no lock hours ahead"

    # ------------------------------------------------------------ lock hours, websites, administrator guard
    def window_flow(self):
        from .pages_b import WindowForm
        form = WindowForm()
        m = self.new_modal().build("Add lock hours", "Choose the days and times when these apps are closed automatically.",
                                  form, "Add", validator=form.valid, icon="clock", width=540)
        form.changed.connect(m.revalidate)
        if not m.exec_modal():
            return False
        w = self.store.add_window(form.values())
        persist_protection_async(True, self.store)
        self.guard.attempts = 0
        self.guard.ensure()
        self.session.changed.emit()
        self.toast("Lock hours added. They can only be removed with the release phrase.", "success")
        return w

    def release_window_flow(self, w):
        cool = int(self.store.settings.get("long_cooldown", 600))
        if self._typed_modal("Remove lock hours?", f"“{w.get('name') or 'Lock hours'}” will stop protecting you. "
                             f"Removing a commitment should take effort - take the time to be sure.",
                             "Remove lock hours", "RELEASE", cool, "lock"):
            self.guard.release(windows=[w["id"]])
            self.session.changed.emit()
            self.toast("Lock hours removed.", "warn")
            return True
        return False

    def site_flow(self):
        from . import hosts as hostsmod
        from PySide6.QtWidgets import QLineEdit as _LE
        from .widgets import Chip
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        ed = _LE()
        ed.setPlaceholderText("Website, e.g. youtube.com")
        lay.addWidget(ed)
        row = QHBoxLayout()
        row.setSpacing(8)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        for i, (nm, dom) in enumerate(hostsmod.PRESETS):
            c = Chip(nm)
            c.clicked.connect(lambda _=False, d=dom, n=nm: (ed.setText(d), ed.setProperty("nm", n)))
            (row if i < 5 else row2).addWidget(c)
        row.addStretch(1)
        row2.addStretch(1)
        lay.addLayout(row)
        lay.addLayout(row2)
        err = label("", 12, color=T.red, wrap=True)
        lay.addWidget(err)

        def valid():
            d = hostsmod.normalize(ed.text())
            err.setText("")
            if not ed.text().strip():
                return False
            if not d:
                err.setText("That does not look like a website address.")
                return False
            if self.store.find_exe(d):
                err.setText("This website is already in the list.")
                return False
            return True
        m = self.new_modal().build("Add website", "The site is blocked in every browser while a session runs, during lock "
                                  "hours, or while locked. Administrator permission is needed once.", body, "Add",
                                  validator=valid, icon="globe", width=560)
        ed.textChanged.connect(lambda _t: m.revalidate())
        if not m.exec_modal():
            return None
        d = hostsmod.normalize(ed.text())
        name = next((n for n, dom in hostsmod.PRESETS if dom == d), d)      # the chip text used to stay behind when the
        #                                                                     address was edited afterwards
        from .store import uid
        a = {"id": uid(), "name": name, "exe": d, "category": "Sites", "kind": "site", "enabled": True,
             "custom": True, "path": ""}
        self.store.apps.append(a)
        self.store.save_apps()
        self.session.sync_rules()
        self.toast(f"{name} added and blocked." + ("" if self.guard.status().get("elevated") else " Enable the administrator guard to enforce it."), "success")
        return a

    def enable_admin_guard(self):
        if not self.confirm("Enable the administrator guard?", "Windows will ask for permission once. After that the guard "
                            "starts with administrator rights at sign-in. This is what lets VOIDLOCK block websites and "
                            "close programs that run as administrator.", "Continue", False, "shield-check"):
            return
        ok, msg = self.guard.install_admin()
        if not ok:
            return self.toast(msg or "Could not start the elevated setup.", "error")
        self.toast("Setting up… accept the Windows prompt. The status updates in a few seconds.", "info")

    def disable_admin_guard(self):
        if self.confirm("Remove the administrator guard?", "Website blocking stops working until you enable it again.",
                        "Remove", True, "warn"):
            self.store.p_admin_flag.unlink(missing_ok=True)
            self.toast("Removed. If Windows asks, accept it to delete the task.", "info")
            self.guard.stop()
            try:
                import ctypes
                base = self.guard._cmd()
                params = " ".join(f'"{c}"' for c in [a for a in base[1:] if a != "--guard"] + ["--remove-admin-guard"])
                ctypes.windll.shell32.ShellExecuteW(None, "runas", base[0], params, None, 0)
            except Exception:
                pass

    # ------------------------------------------------------------ updates (GitHub releases)
    # Flow: check -> (auto) download in the background with a live percentage -> verified file waits on disk ->
    # the person is asked "install now or later?" -> "later" asks again every UPDATE_REMIND seconds.
    UPDATE_EVERY = 3 * 3600          # automatic check interval while the program is open
    UPDATE_REMIND = 6 * 3600         # a downloaded update that was not installed is offered again this often

    def _set_update_status(self, text):
        self.update_status = text
        pg = self.pages.get("settings")
        if pg is not None and self.current_key() == "settings":
            pg.refresh_update_box()

    def _launch(self, attr, worker):
        """Start a worker thread. The previous one is kept alive (never dropped while it may still be finishing,
        which would abort the whole program with 'QThread: Destroyed while thread is still running')."""
        old = getattr(self, attr, None)
        if old is not None:
            self._retired.append(old)
        setattr(self, attr, worker)
        worker.start()

    def _upd_dir(self):
        return self.store.home / "updates"

    def check_updates(self, manual=False, startup=False):
        s = self.store.settings
        if not manual:
            if not s.get("update_check"):
                return
            age = time.time() - float(s.get("update_last_check", 0))
            if age < (10 * 60 if startup else self.UPDATE_EVERY):
                return                              # (at start-up: unless we looked very recently)
            if self.update_info and not startup:
                return                              # already known; the download / reminder logic handles it
        if self._upd_worker and self._upd_worker.isRunning():
            return
        w = UpdateWorker("check")
        w.checked.connect(lambda i: self._on_checked(i, manual))
        w.failed.connect(lambda m: self._on_update_failed(m, manual))
        self._set_update_status("Checking for updates…")
        self._launch("_upd_worker", w)

    def _on_checked(self, info, manual):
        s = self.store.settings
        s["update_last_check"] = time.time()
        self.store.save_settings()
        if info and info["tag"] == s.get("update_last_tag"):
            self.update_info = None
            self._set_update_status("The latest release has the same version number as this app. Bump __version__ before tagging.")
            return
        self.update_info = info
        if info is None:
            self.update_ready = None
            self._set_update_status("You are up to date.")
            if manual:
                self.toast("You are up to date.", "success")
            return
        if self.update_ready and s.get("update_ready_tag") != info["tag"]:
            self.update_ready = None                     # an even newer release came out: the waiting file is outdated
            self.update_progress = None
        if self.update_ready or self._downloading:
            return self._set_update_status(f"Version {info['version']} is available.")
        if s.get("update_ready_tag") == info["tag"]:    # a finished download from an earlier run may still be on disk
            w = UpdateWorker("verify", info=info, dest=str(self._upd_dir()))
            w.verified.connect(lambda p, i=info: self._on_verified(p, i, manual))
            return self._launch("_dl_worker", w)
        self._offer_update(info, manual)

    def _on_verified(self, path, info, manual):
        if path:
            return self._mark_ready(path, info, ask_now=False)
        self.store.settings.pop("update_ready_tag", None)
        self.store.save_settings()
        self._offer_update(info, manual)

    def _offer_update(self, info, manual):
        s = self.store.settings
        v = info["version"]
        self._set_update_status(f"Version {v} is available.")
        auto = bool(s.get("update_auto_install")) and not manual
        if s.get("update_notified") != info["tag"]:     # tell the person once per new version
            s["update_notified"] = info["tag"]
            self.store.save_settings()
            self.notify_popup("UPDATE AVAILABLE",
                              (f"Version {v} is out. Downloading it now - you will be asked before it is installed."
                               if auto else f"Version {v} is out. Open Settings to download it."))
            self.play_sound("done")
        if auto:
            self.download_update(auto=True)
        elif manual:
            self.toast(f"Update {v} is available. Open Settings to download it.", "info")

    def _on_update_failed(self, msg, manual):
        self._upd_applying = False
        self._set_update_status(msg)
        if manual:
            self.toast(msg, "error")

    # ---- downloading
    def download_update(self, auto=False):
        info = self.update_info
        if not info or self.update_ready or self._downloading:
            return
        if not getattr(sys, "frozen", False):
            return self._set_update_status("Updates install into the built VoidLock.exe. When running from source, use git pull.")
        self._downloading = True
        self.update_progress = 0
        w = UpdateWorker("download", info=info, dest=str(self._upd_dir()))
        w.progress.connect(self._on_update_progress)
        w.downloaded.connect(lambda path, i=info: self._mark_ready(path, i, ask_now=True))
        w.failed.connect(lambda m: self._on_download_failed(m, auto))
        self._set_update_status("Downloading update…")
        self._launch("_dl_worker", w)

    def _on_update_progress(self, p):
        if not self._downloading or p == self.update_progress:
            return                                       # the worker reports every chunk; only a new percentage matters
        self.update_progress = p
        self._set_update_status("Verifying update…" if p >= 99 else f"Downloading update… {p}%")

    def _on_download_failed(self, msg, auto):
        self._downloading = False
        self.update_progress = None
        self._on_update_failed(msg, True)
        if auto and self._auto_retries < 3:              # a flaky connection / VPN: try again later without being asked
            self._auto_retries += 1
            QTimer.singleShot(30 * 60 * 1000, lambda: self.download_update(auto=True))

    def _mark_ready(self, path, info, ask_now):
        """A verified VoidLock.exe is waiting in the updates folder."""
        s = self.store.settings
        self._downloading = False
        self.update_ready = str(path)
        self.update_progress = 100
        s["update_ready_tag"] = info["tag"]
        s["update_ready_version"] = info["version"]
        if ask_now:
            s["update_remind_at"] = 0
        self.store.save_settings()
        self._set_update_status(f"Version {info['version']} is downloaded and ready to install.")
        self._update_tick()

    # ---- asking: install now or later
    def _update_tick(self):
        """Once a minute: if a downloaded update is waiting and its reminder is due, ask - but only when the person is
        really looking at the program, never during a session, and never on top of another dialog."""
        if not self.update_ready or self._asking_update or self._upd_applying:
            return
        if self.session.active or self.root.findChildren(Modal) or self._touring or self._intro_busy:
            return
        s = self.store.settings
        due = time.time() >= float(s.get("update_remind_at", 0) or 0)
        looking = self.isVisible() and not self.isMinimized() and self.isActiveWindow()
        if looking and (due or self._ask_on_show):
            self._ask_install()
        elif due and not looking:
            s["update_remind_at"] = time.time() + self.UPDATE_REMIND
            self.store.save_settings()
            self._ask_on_show = True                     # ask as soon as the window is in front again
            v = s.get("update_ready_version", "")
            self.notify_popup("UPDATE READY", f"Version {v} is downloaded and ready to install. "
                                              f"Open VOIDLOCK to install it now or later.")

    def _ask_install(self):
        s = self.store.settings
        v = s.get("update_ready_version", "")
        self._asking_update = True
        try:
            m = self.new_modal().build(
                "Update ready",
                f"Version {v} is downloaded and verified. Install it now? VOIDLOCK restarts; sessions and locks keep going.\n"
                f"Choose Later and VOIDLOCK asks again in 6 hours.",
                None, "Install now", "Later", False, icon="download")
            ok = m.exec_modal()
        finally:
            self._asking_update = False
        self._ask_on_show = False
        if ok:
            return self._apply_ready()
        s["update_remind_at"] = time.time() + self.UPDATE_REMIND
        self.store.save_settings()
        self.toast("Okay. I will remind you again in 6 hours.", "info")

    def install_update(self, auto=False):
        """The Settings button: downloads when nothing is downloaded yet, otherwise asks the same question."""
        if self.update_ready:
            return self._ask_install()
        if self._downloading:
            return self.toast("The update is already downloading.", "info")
        self.download_update(auto=False)

    def _apply_ready(self):
        path = self.update_ready
        if self.session.active:
            return self.toast("Finish the current session first.", "warn")
        if not path or not Path(path).is_file():
            self.update_ready = None
            self.update_progress = None
            self.store.settings.pop("update_ready_tag", None)
            self.store.save_settings()
            return self._set_update_status("The downloaded update is no longer there. Download it again.")
        self._upd_applying = True
        self._apply_downloaded(path)

    def _apply_downloaded(self, path):
        s = self.store.settings
        try:
            updater.apply(path)
        except updater.UpdateError as e:
            return self._on_update_failed(str(e), True)
        s["update_last_tag"] = (self.update_info or {}).get("tag") or s.get("update_ready_tag", "")
        for k in ("update_ready_tag", "update_ready_version", "update_remind_at"):
            s.pop(k, None)
        self.store.save_settings()
        if not (self.session.active or self.store.active_locks()):
            self.guard.stop()          # nothing enforced right now: let the new guard code take over
        self.toast("Update installed. Restarting…", "success")
        QTimer.singleShot(900, self.restart_app)

    # ------------------------------------------------------------ multi-day locks
    def lock_flow(self, apps, extend=False):
        apps = [a for a in apps if not is_protected(a["exe"])]
        if not apps:
            return self.toast("Nothing to lock.", "warn")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(label("Lock duration", 13, QFont.Weight.DemiBold), 1)
        days = Stepper(7, 1, 365, 1, " d")
        row.addWidget(days)
        lay.addLayout(row)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        from .widgets import Chip
        for d in (1, 3, 7, 10, 14, 30):
            c = Chip(f"{d} d")
            c.clicked.connect(lambda _=False, d=d: days.set_value(d))
            chips.addWidget(c)
        chips.addStretch(1)
        lay.addLayout(chips)
        until_l = label("", 13, QFont.Weight.DemiBold, color=T.cyan, wrap=True)
        lay.addWidget(until_l)
        mins = int(self.store.settings.get("long_cooldown", 600)) // 60
        warn = f"These apps are closed automatically - even with no session running and after restarting " \
               f"the PC. Releasing early needs the phrase RELEASE and a {mins}-minute wait."
        lay.addWidget(label(warn, 12, color=T.text3, wrap=True))
        if any(a["category"] == "Browsers" for a in apps):
            lay.addWidget(label("Warning: this includes a web browser you may need for studying.", 12,
                                color=T.amber, wrap=True))

        trusted = self.guard.trusted_now()      # the PC clock can be wrong on purpose; the guard measures with its own

        def base_until(a):
            cur = self.store.lock_for(a["exe"], trusted)
            return max(trusted, float(cur["until"])) if (cur and extend) else trusted

        def upd(_v=None):
            until = base_until(apps[0]) + days.value() * 86400
            until_l.setText(f"Locked until {i18n.fmt_when(datetime.fromtimestamp(until))}")
        days.valueChanged.connect(upd)
        upd()
        title = "Extend lock" if extend else "Lock for several days"
        names = ", ".join(a["name"] for a in apps[:3]) + (f" +{len(apps) - 3}" if len(apps) > 3 else "")
        m = self.new_modal().build(title, names, body, "Extend lock" if extend else "Lock now", "Cancel",
                                  False, cooldown=3, icon="lock", width=520)
        if not m.exec_modal():
            return False
        for a in apps:
            self.store.add_lock(a["exe"], a["name"], base_until(a) + days.value() * 86400)
            a["enabled"] = True
        self.store.save_apps()
        self.store.refresh_locks()
        persist_protection_async(True, self.store)
        self.guard.attempts = 0
        self.guard.ensure()
        self.session.sync_rules()
        self.session.changed.emit()
        self.toast(f"{len(apps)} app(s) locked for {days.value()} day(s).", "success")
        return True

    def release_flow(self, app):
        cool = int(self.store.settings.get("long_cooldown", 600))
        lk = self.store.lock_for(app["exe"])
        if not lk:
            return
        until = i18n.fmt_when(datetime.fromtimestamp(lk["until"]))
        if self._typed_modal("Release lock early?", f"{app['name']} is locked until {until}. Releasing it "
                             f"breaks your commitment. Take the time to be sure.", "Release lock", "RELEASE",
                             cool, "lock"):
            self.guard.release_locks([app["exe"]])
            self.session.changed.emit()
            self.toast(f"{app['name']} was released.", "warn")

    def restart_app(self):
        import subprocess
        cmd = [sys.executable] + ([] if getattr(sys, "frozen", False) else [sys.argv[0]])
        cmd += ["--after", str(__import__("os").getpid()), "--home", str(self.store.home)]
        try:
            subprocess.Popen(cmd, close_fds=True, env=child_env())
        except Exception as e:
            return self.toast(f"Could not restart: {e}", "error")
        self.scanner.stop()
        if self.tray is not None:
            self.tray.hide()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    # ------------------------------------------------------------ schedule
    def next_scheduled(self):
        now = datetime.now()
        best = None
        for e in self.store.schedule:
            if not e.get("enabled", True):
                continue
            try:
                h, m = [int(x) for x in e["time"].split(":")]
            except (KeyError, TypeError, ValueError):
                continue
            for add in range(8):
                d = (now + timedelta(days=add)).replace(hour=h, minute=m, second=0, microsecond=0)
                if d.weekday() == e["day"] and d > now:
                    if best is None or d < best[0]:
                        best = (d, e)
                    break
        if not best:
            return None
        d, e = best
        return f"{i18n.day_name(d.weekday())} {i18n.digits(e['time'])}" + (f" · {e['subject']}" if e.get("subject") else "") + " · " + tr(f"{e['minutes']} min")

    LATE_START_MIN = 30        # a scheduled session is still offered this long after its time (app opened late)

    def _check_schedule(self, now):
        if self._sched_busy or self.root.findChildren(Modal):
            return                                  # never stack a dialog on top of another one
        today = now.date().isoformat()
        for e in self.store.schedule:
            try:
                if not e.get("enabled", True) or e["day"] != now.weekday() or e.get("last_fired") == today:
                    continue
                h, m = [int(x) for x in e["time"].split(":")]
                due = now.replace(hour=h, minute=m, second=0, microsecond=0)
                late = (now - due).total_seconds()
                if not 0 <= late <= self.LATE_START_MIN * 60:
                    continue
            except (KeyError, TypeError, ValueError):
                continue                            # a broken entry must not stop the others
            e["last_fired"] = today
            self.store.save_schedule()
            name = e.get("subject") or "Focus session"
            if self.session.active:
                self.toast(f"Scheduled session “{name}” skipped - a session is running.", "warn")
                return
            if e.get("auto_start"):
                self.notify_popup("SESSION STARTING", f"{name} · {e['minutes']} min starts now.")
                self.start_session(e["minutes"], e.get("subject", ""), False)
                return
            self._sched_busy = True
            try:
                msg = f"{name} · {e['minutes']} min is due now."
                if late >= 120:
                    msg = f"{name} · {e['minutes']} min was due {int(late // 60)} minutes ago. Start it now?"
                if self.confirm("Scheduled session", msg, "Start now", False, "schedule"):
                    self.start_session(e["minutes"], e.get("subject", ""), False)
            finally:
                self._sched_busy = False
            return

    # ------------------------------------------------------------ study data
    def _repair_subjects(self):
        """Hours of subjects that were deleted and added again by hand lost their subject (new id). The old names are in
        the backups: give those hours back to the subject with the same name."""
        try:
            backups = [read_json(b["path"] / "study.json", None) for b in self.store.list_backups()]
            rel, named = self.study.repair_subjects([b for b in backups if isinstance(b, dict)])
        except Exception:
            return
        if rel or named:
            self.toast(i18n.tr(f"Restored the hours of {rel + named} deleted subjects."), "success")
            pg = self.pages.get("study")
            if pg:
                pg.build_tiles()
                pg.build_log()
                pg.refresh()

    def _check_exams(self, now):
        """A reminder the day before an exam and on its day (once each)."""
        today = now.date()
        changed = False
        for e in self.study.exams():
            try:
                left = (date.fromisoformat(e["date"]) - today).days
            except ValueError:
                continue
            kind = "today" if left == 0 else "tomorrow" if left == 1 else None
            if not kind or e.get("notified") == f"{kind}:{today.isoformat()}":
                continue
            e["notified"] = f"{kind}:{today.isoformat()}"
            changed = True
            self.notify_popup("EXAM TODAY" if kind == "today" else "EXAM TOMORROW", e["name"], 12000)
            self.play_sound("done")
        if changed:
            self.study.save()

    # ------------------------------------------------------------ classes
    def _check_classes(self, now):
        """Reminder N minutes before a class (default 15) and a small note when it begins."""
        due = classtools.due_reminders(self.store.classes, now)
        if not due:
            return
        for c, kind, left in due:
            classtools.mark_done(c, kind, now)
            place = f" · {c['place']}" if c.get("place") else ""
            if kind == "soon":
                self.notify_popup("CLASS SOON", i18n.tr(f"{c['name']} starts in {left} minutes") + place, 12000)
                self.play_sound("done")
            else:
                self.toast(i18n.tr(f"{c['name']} is starting now") + place, "info")
        self.store.save_classes()
        if self.current_key() == "schedule":
            self.pages["schedule"].refresh()

    def class_status(self, now=None):
        """(text, color, tooltip) for the top-bar pill, or None when there are no classes."""
        now = now or datetime.now()
        state, c, s, e = classtools.current_or_next(self.store.classes, now)
        if not state:
            return None
        name = c["name"] if len(c["name"]) <= 18 else c["name"][:17] + "…"
        place = f" · {c['place']}" if c.get("place") else ""
        if state == "now":
            return (i18n.tr(f"Class now: {name} · ends in {i18n.fmt_remaining((e - now).total_seconds())}"),
                    T.green, f"{c['name']}{place}")
        delta = (s - now).total_seconds()
        when = (i18n.fmt_in(delta) if delta < 86400
                else f"{i18n.day_name(s.weekday())} {i18n.digits(s.strftime('%H:%M'))}")
        color = T.amber if delta <= int(c.get("remind", 15)) * 60 else T.violet
        return i18n.tr(f"Next class: {name} · {when}"), color, f"{c['name']}{place} · {i18n.digits(s.strftime('%H:%M'))}"

    def update_class_pill(self, now=None):
        st = self.class_status(now)
        pill = self.topbar.class_pill
        if not st:
            if pill.isVisible():
                pill.setVisible(False)
            return
        text, color, tip = st
        if getattr(self, "_class_txt", None) != (text, color):
            self._class_txt = (text, color)
            pill.set(text, color)
            pill.setToolTip(tip)
        if not pill.isVisible():
            pill.setVisible(True)

    def schedule_summary(self):
        parts = []
        st = self.class_status()
        if st:
            parts.append(st[0])
        nxt = self.next_scheduled()
        if nxt:
            parts.append(i18n.tr(f"Next session: {nxt}"))
        return "   ·   ".join(parts) if parts else i18n.tr("Nothing upcoming.")
