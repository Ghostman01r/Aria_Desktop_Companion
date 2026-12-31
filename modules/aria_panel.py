"""
Aria — Dark Bento-Grid Control Panel
Compact, data-driven PySide6 dashboard with animated pill toggle switches,
segmented mood/placement chips, live status pills (including Eco Power Saver
& Context), and a Break Guard progress bar.
"""

from typing import Dict, List, Tuple
import time
from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

# Data-driven toggle rows: (setting_key, display_label)
REFLEX_ROWS: List[Tuple[str, str]] = [
    ("reflex_battery", "Battery & charger"),
    ("reflex_power_saver", "Power Saver Eco mode"),
    ("reflex_load", "High CPU / RAM"),
    ("reflex_music", "Music dance"),
    ("reflex_beat_sync", "Live beat sync"),
    ("reflex_screenshot", "Screenshot flash"),
]

CONTEXT_ROWS: List[Tuple[str, str]] = [
    ("ctx_fullscreen_hide", "FS video hide / app shrink"),
    ("ctx_auto_focus", "Auto-Focus & Flow Halo"),
    ("ctx_lecture_mode", "Lecture / chill mode"),
    ("ctx_reels_guard", "Instagram Reels guard"),
]

LIFE_PHYSICS_ROWS: List[Tuple[str, str]] = [
    ("reflex_time_rhythm", "Time-of-day glow"),
    ("reflex_wifi", "Wi-Fi / hotspot watch"),
    ("reflex_trash", "Trash-drop recycle"),
    ("reflex_quirks", "Idle quirks"),
    ("reflex_wisdom", "Rare quotes & facts (4-5h)"),
    ("fx_physics", "Flame inertia & drop"),
    ("fx_hands", "Occasional ember hands"),
]

BEHAVIOR_ROWS: List[Tuple[str, str]] = [
    ("show_bubbles", "Speech bubbles"),
    ("track_cursor", "Eyes & hover pet"),
    ("voice_enabled", "Voice (AnaNeural)"),
    ("wake_enabled", "Hey Aria wake word"),
    ("allow_input_control", "Keyboard & UI control")
]

MOOD_CHIPS: List[Tuple[str, str, str]] = [
    ("idle", "Idle", "orange"),
    ("focus", "Focus", "cyan"),
    ("music", "Music", "orange"),
    ("cpu", "CPU", "orange"),
    ("tired", "Tired", "orange"),
    ("sleep", "Sleep", "cyan"),
]

MOVE_CHIPS: List[Tuple[str, str]] = [
    ("wander", "Free Roam"),
    ("perch", "Perch"),
    ("stay", "Stay Put"),
]

IDLE_SLEEP_CHIPS: List[Tuple[int, str]] = [
    (0, "Off"),
    (60, "1m"),
    (180, "3m"),
    (300, "5m"),
]

STRETCH_INTERVALS: Tuple[int, ...] = (25, 45, 50, 60, 90)


BENTO_QSS = """
QWidget#AriaPanel {
    background-color: #0b0d12;
    color: #e4e4e7;
    font-family: "Segoe UI";
    font-size: 12px;
}
QFrame#BentoCard {
    background-color: #13161f;
    border: 1px solid #222736;
    border-radius: 12px;
}
QFrame#HeaderCard {
    background-color: #13161f;
    border: 1px solid #262c3d;
    border-radius: 12px;
}
QLabel#BrandTitle {
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
}
QLabel#BrandSub {
    color: #9ca3af;
    font-size: 11px;
}
QLabel#CardTitle {
    color: #71717a;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.9px;
}
QLabel#RowLabel {
    color: #d4d4d8;
    font-size: 11px;
}
QLabel#Muted {
    color: #8b92a5;
    font-size: 10px;
}
QLabel#StatusPill {
    background-color: #1b202e;
    border: 1px solid #2a3145;
    border-radius: 9px;
    color: #d4d4d8;
    font-size: 10px;
    font-weight: 600;
    padding: 3px 8px;
}
QLabel#StatusPill[tone="orange"] {
    background-color: rgba(249, 115, 22, 0.14);
    border-color: rgba(249, 115, 22, 0.45);
    color: #fdba74;
}
QLabel#StatusPill[tone="cyan"] {
    background-color: rgba(34, 211, 238, 0.13);
    border-color: rgba(34, 211, 238, 0.42);
    color: #a5f3fc;
}
QLabel#StatusPill[tone="green"] {
    background-color: rgba(34, 197, 94, 0.13);
    border-color: rgba(34, 197, 94, 0.40);
    color: #86efac;
}
QLabel#StatusPill[tone="red"] {
    background-color: rgba(239, 68, 68, 0.15);
    border-color: rgba(239, 68, 68, 0.45);
    color: #fca5a5;
}
QPushButton#ChipBtn {
    background-color: #1a1f2c;
    border: 1px solid #293042;
    border-radius: 8px;
    color: #d4d4d8;
    padding: 4px 6px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#ChipBtn:hover {
    background-color: #232a3b;
    border-color: #3d4760;
}
QPushButton#ChipBtn:checked {
    background-color: rgba(249, 115, 22, 0.20);
    border-color: #f97316;
    color: #fed7aa;
}
QPushButton#ChipBtn[accent="cyan"]:checked {
    background-color: rgba(34, 211, 238, 0.18);
    border-color: #22d3ee;
    color: #cffafe;
}
QPushButton#ActionBtn {
    background-color: #1b202d;
    border: 1px solid #2b3244;
    border-radius: 8px;
    color: #e4e4e7;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#ActionBtn:hover {
    background-color: #252c3e;
    border-color: #424d68;
}
QPushButton#PrimaryBtn {
    background-color: #f97316;
    border: none;
    border-radius: 8px;
    color: #0b0d12;
    padding: 6px 12px;
    font-size: 11px;
    font-weight: 700;
}
QPushButton#PrimaryBtn:hover {
    background-color: #fb923c;
}
QPushButton#DangerBtn {
    background-color: #1b171c;
    border: 1px solid #3f262c;
    border-radius: 8px;
    color: #fca5a5;
    padding: 4px 11px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#DangerBtn:hover {
    background-color: #2a1a1f;
    border-color: #7f1d1d;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #252b3b;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #f97316;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #fff7ed;
    border: 2px solid #f97316;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}
QProgressBar#StreakBar {
    background-color: #1f2534;
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
}
QProgressBar#StreakBar::chunk {
    background-color: #f97316;
    border-radius: 3px;
}
"""


class ToggleSwitch(QAbstractButton):
    """Smooth animated pill toggle switch (zero external dependencies)."""

    def __init__(self, checked: bool = False, accent: str = "#f97316", parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(32, 17)

        self._accent = QColor(accent)
        self._off_bg = QColor("#283042")
        self._knob_pos = 1.0 if checked else 0.0

        self._anim = QPropertyAnimation(self, b"knob_pos", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._on_toggled)

    def sizeHint(self) -> QSize:
        return QSize(32, 17)

    def _get_knob_pos(self) -> float:
        return self._knob_pos

    def _set_knob_pos(self, val: float) -> None:
        self._knob_pos = float(val)
        self.update()

    knob_pos = Property(float, _get_knob_pos, _set_knob_pos)

    def _on_toggled(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._knob_pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def setCheckedInstant(self, checked: bool) -> None:
        self._anim.stop()
        self.blockSignals(True)
        self.setChecked(checked)
        self._knob_pos = 1.0 if checked else 0.0
        self.blockSignals(False)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self._knob_pos
        bg = QColor(
            int(self._off_bg.red() + (self._accent.red() - self._off_bg.red()) * t),
            int(self._off_bg.green() + (self._accent.green() - self._off_bg.green()) * t),
            int(self._off_bg.blue() + (self._accent.blue() - self._off_bg.blue()) * t),
        )
        w, h = float(self.width()), float(self.height())
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), h * 0.5, h * 0.5)

        d = h - 4.0
        x = 2.0 + (w - d - 4.0) * t
        p.setBrush(QColor("#f8fafc"))
        p.drawEllipse(QRectF(x, 2.0, d, d))
        p.end()


class FlameBadge(QWidget):
    """Tiny vector flame emblem for the control panel header."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(28, 28)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        p.setBrush(QColor(249, 115, 22, 34))
        p.drawRoundedRect(QRectF(0, 0, 28, 28), 8, 8)

        path = QPainterPath()
        path.moveTo(14.0, 4.5)
        path.cubicTo(19.5, 9.5, 21.0, 15.0, 19.2, 19.8)
        path.cubicTo(17.8, 23.0, 10.2, 23.0, 8.8, 19.8)
        path.cubicTo(7.0, 15.2, 9.2, 10.2, 14.0, 4.5)
        path.closeSubpath()

        grad = QRadialGradient(14.0, 17.5, 11.5)
        grad.setColorAt(0.0, QColor(255, 245, 185))
        grad.setColorAt(0.55, QColor(251, 146, 60))
        grad.setColorAt(1.0, QColor(234, 88, 12))
        p.setBrush(grad)
        p.drawPath(path)

        p.setBrush(QColor(22, 16, 14))
        p.drawEllipse(QPointF(11.8, 17.0), 1.1, 1.9)
        p.drawEllipse(QPointF(16.2, 17.0), 1.1, 1.9)
        p.end()


def _make_card(title: str = "") -> Tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("BentoCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(11, 9, 11, 9)
    lay.setSpacing(6)
    if title:
        hdr = QLabel(title)
        hdr.setObjectName("CardTitle")
        lay.addWidget(hdr)
    return card, lay


def _make_pill(text: str, tone: str = "neutral") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("StatusPill")
    lbl.setProperty("tone", tone)
    return lbl


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class AriaControlPanel(QWidget):
    """Compact dark-mode Bento-grid dashboard for Aria."""

    def __init__(self, aria) -> None:
        super().__init__()
        self.aria = aria
        self._syncing = False
        self._switches: Dict[str, ToggleSwitch] = {}
        self._mood_btns: Dict[str, QPushButton] = {}
        self._move_btns: Dict[str, QPushButton] = {}
        self._idle_btns: Dict[int, QPushButton] = {}
        self._stretch_btns: Dict[int, QPushButton] = {}

        self.setObjectName("AriaPanel")
        self.setWindowTitle("Aria — Control Panel")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setFixedWidth(612)
        self.setStyleSheet(BENTO_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(11, 11, 11, 11)
        root.setSpacing(9)

        # ------------------------------------------------------------------
        # 1. Header Strip (Brand + Live Pills + Say Hi)
        # ------------------------------------------------------------------
        header_card = QFrame()
        header_card.setObjectName("HeaderCard")
        hl = QVBoxLayout(header_card)
        hl.setContentsMargins(11, 9, 11, 9)
        hl.setSpacing(7)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(FlameBadge())

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        brand = QLabel("Aria")
        brand.setObjectName("BrandTitle")
        self.status_label = QLabel("Idle · Free Roam")
        self.status_label.setObjectName("BrandSub")
        title_col.addWidget(brand)
        title_col.addWidget(self.status_label)
        top_row.addLayout(title_col)
        top_row.addStretch()

        self.eco_pill = _make_pill("Eco 15fps", "green")
        self.eco_pill.hide()
        self.time_pill = _make_pill("Evening", "orange")
        self.net_pill = _make_pill("Online", "green")
        top_row.addWidget(self.eco_pill)
        top_row.addWidget(self.time_pill)
        top_row.addWidget(self.net_pill)

        say_btn = QPushButton("Say Hi")
        say_btn.setObjectName("PrimaryBtn")
        say_btn.setCursor(Qt.PointingHandCursor)
        say_btn.clicked.connect(self._test_speech)
        top_row.addWidget(say_btn)
        hl.addLayout(top_row)

        vitals_row = QHBoxLayout()
        vitals_row.setSpacing(5)
        self.bat_pill = _make_pill("Bat —", "neutral")
        self.cpu_pill = _make_pill("CPU —", "neutral")
        self.ram_pill = _make_pill("RAM —", "neutral")
        self.media_pill = _make_pill("No music", "neutral")
        self.ctx_pill = _make_pill("Context: Normal", "neutral")
        self.mic_pill = _make_pill("Mic: Ready", "green")
        vitals_row.addWidget(self.bat_pill)
        vitals_row.addWidget(self.cpu_pill)
        vitals_row.addWidget(self.ram_pill)
        vitals_row.addWidget(self.media_pill)
        vitals_row.addWidget(self.mic_pill)
        vitals_row.addWidget(self.ctx_pill)
        vitals_row.addStretch()
        hl.addLayout(vitals_row)

        root.addWidget(header_card)

        # ------------------------------------------------------------------
        # 2. 2-Column Bento Grid (3 Balanced Rows = 6 Tiles)
        # ------------------------------------------------------------------
        grid = QGridLayout()
        grid.setSpacing(9)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        # --- Tile 1 (Row 0, Col 0): MOOD & QUICK ACTIONS ---
        mood_card, ml = _make_card("MOOD & QUICK ACTIONS")
        mood_grid = QGridLayout()
        mood_grid.setSpacing(5)
        for i, (key, label, accent) in enumerate(MOOD_CHIPS):
            btn = QPushButton(label)
            btn.setObjectName("ChipBtn")
            btn.setProperty("accent", accent)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._on_mood_clicked(k))
            mood_grid.addWidget(btn, i // 3, i % 3)
            self._mood_btns[key] = btn
        ml.addLayout(mood_grid)

        act_row = QHBoxLayout()
        act_row.setSpacing(5)
        cuddle_btn = QPushButton("Cuddle")
        cuddle_btn.setObjectName("ActionBtn")
        cuddle_btn.setCursor(Qt.PointingHandCursor)
        cuddle_btn.clicked.connect(self.aria.trigger_cuddle)

        self.sleep_btn = QPushButton("Sleep")
        self.sleep_btn.setObjectName("ActionBtn")
        self.sleep_btn.setCursor(Qt.PointingHandCursor)
        self.sleep_btn.clicked.connect(self._toggle_sleep)

        zip_btn = QPushButton("Zip")
        zip_btn.setObjectName("ActionBtn")
        zip_btn.setCursor(Qt.PointingHandCursor)
        zip_btn.clicked.connect(
            lambda: (self.aria.flee_cursor(), self.aria.log_event("Zipped across desktop"))
        )

        wave_btn = QPushButton("Wave")
        wave_btn.setObjectName("ActionBtn")
        wave_btn.setCursor(Qt.PointingHandCursor)
        wave_btn.clicked.connect(self.aria.trigger_wave)

        act_row.addWidget(cuddle_btn)
        act_row.addWidget(self.sleep_btn)
        act_row.addWidget(zip_btn)
        act_row.addWidget(wave_btn)
        ml.addLayout(act_row)

        # Compact Break Guard inside Mood & Study column? No—keep Break Guard dedicated in Row 2!
        # Put Recent Activity preview right here under quick actions so Row 1 & Row 2 stay airy!
        act_hdr = QLabel("RECENT ACTIVITY")
        act_hdr.setObjectName("CardTitle")
        ml.addSpacing(3)
        ml.addWidget(act_hdr)
        self.log_labels: List[QLabel] = []
        for _ in range(3):
            lbl = QLabel("—")
            lbl.setStyleSheet("color: #52525b; font-size: 10px;")
            ml.addWidget(lbl)
            self.log_labels.append(lbl)
        ml.addStretch()
        grid.addWidget(mood_card, 0, 0)

        # --- Tile 2 (Row 0, Col 1): PLACEMENT & APPEARANCE ---
        place_card, pl = _make_card("PLACEMENT & APPEARANCE")
        move_row = QHBoxLayout()
        move_row.setSpacing(5)
        for mode, label in MOVE_CHIPS:
            btn = QPushButton(label)
            btn.setObjectName("ChipBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mode: self._on_move_clicked(m))
            move_row.addWidget(btn)
            self._move_btns[mode] = btn
        pl.addLayout(move_row)

        size_hdr = QHBoxLayout()
        size_hdr.addWidget(self._row_label("Flame size"))
        size_hdr.addStretch()
        self.size_val = QLabel("108 px")
        self.size_val.setObjectName("Muted")
        size_hdr.addWidget(self.size_val)
        pl.addLayout(size_hdr)

        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(64, 148)
        self.size_slider.valueChanged.connect(self._on_size_changed)
        pl.addWidget(self.size_slider)

        roam_hdr = QHBoxLayout()
        roam_hdr.addWidget(self._row_label("Roam interval"))
        roam_hdr.addStretch()
        self.roam_val = QLabel("20 s")
        self.roam_val.setObjectName("Muted")
        roam_hdr.addWidget(self.roam_val)
        pl.addLayout(roam_hdr)

        self.roam_slider = QSlider(Qt.Horizontal)
        self.roam_slider.setRange(6, 60)
        self.roam_slider.valueChanged.connect(self._on_roam_changed)
        pl.addWidget(self.roam_slider)

        idle_row = QHBoxLayout()
        idle_row.setSpacing(4)
        idle_lbl = QLabel("Auto-sleep")
        idle_lbl.setObjectName("Muted")
        idle_row.addWidget(idle_lbl)
        idle_row.addStretch()
        for sec, label in IDLE_SLEEP_CHIPS:
            btn = QPushButton(label)
            btn.setObjectName("ChipBtn")
            btn.setCheckable(True)
            btn.setFixedWidth(36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, s=sec: self._on_idle_clicked(s))
            idle_row.addWidget(btn)
            self._idle_btns[sec] = btn
        pl.addLayout(idle_row)

        for key, label in BEHAVIOR_ROWS:
            pl.addLayout(self._make_toggle_row(key, label))
        grid.addWidget(place_card, 0, 1)

        vol_hdr = QHBoxLayout()
        vol_hdr.addWidget(self._row_label("Voice volume"))
        vol_hdr.addStretch()
        self.vol_val = QLabel("80%")
        self.vol_val.setObjectName("Muted")
        vol_hdr.addWidget(self.vol_val)
        pl.addLayout(vol_hdr)

        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.valueChanged.connect(self._on_vol_changed)
        pl.addWidget(self.vol_slider)

        # --- Tile 3 (Row 1, Col 0): SYSTEM & LAPTOP REFLEXES ---
        reflex_card, rl = _make_card("SYSTEM & LAPTOP REFLEXES")
        for key, label in REFLEX_ROWS:
            accent = "#22c55e" if key == "reflex_power_saver" else "#f97316"
            rl.addLayout(self._make_toggle_row(key, label, accent=accent))

        reflex_foot = QHBoxLayout()
        reflex_foot.setSpacing(6)
        self.beat_status_label = QLabel("Audio sync: Standby")
        self.beat_status_label.setObjectName("Muted")
        reflex_foot.addWidget(self.beat_status_label, 1)

        test_shot_btn = QPushButton("Test Flash")
        test_shot_btn.setObjectName("ActionBtn")
        test_shot_btn.setCursor(Qt.PointingHandCursor)
        test_shot_btn.clicked.connect(lambda: self.aria._on_screenshot_taken("test"))
        reflex_foot.addWidget(test_shot_btn)
        rl.addLayout(reflex_foot)
        grid.addWidget(reflex_card, 1, 0)

        # --- Tile 4 (Row 1, Col 1): LIFE, PHYSICS & HANDS ---
        life_card, ll = _make_card("LIFE, PHYSICS & HANDS")
        for key, label in LIFE_PHYSICS_ROWS:
            ll.addLayout(self._make_toggle_row(key, label))

        life_foot = QHBoxLayout()
        life_foot.setSpacing(6)
        self.life_hint = QLabel("Drag fast for embers · Drop to bounce")
        self.life_hint.setObjectName("Muted")
        life_foot.addWidget(self.life_hint, 1)

        quirk_btn = QPushButton("Test Quirk")
        quirk_btn.setObjectName("ActionBtn")
        quirk_btn.setCursor(Qt.PointingHandCursor)
        quirk_btn.clicked.connect(self.aria.trigger_test_quirk)
        life_foot.addWidget(quirk_btn)
        ll.addLayout(life_foot)
        grid.addWidget(life_card, 1, 1)

        quote_btn = QPushButton("Quote")
        quote_btn.setObjectName("ActionBtn")
        quote_btn.setCursor(Qt.PointingHandCursor)
        quote_btn.clicked.connect(lambda: self.aria.life.trigger_wisdom_now(time.perf_counter()))
        life_foot.addWidget(quote_btn)

        # --- Tile 5 (Row 2, Col 0): CONTEXT AWARENESS ---
        ctx_card, cl = _make_card("CONTEXT AWARENESS")
        for key, label in CONTEXT_ROWS:
            cl.addLayout(self._make_toggle_row(key, label, accent="#22d3ee"))
        self.ctx_detail_label = QLabel("Hides on playing FS video · shrinks on FS app")
        self.ctx_detail_label.setObjectName("Muted")
        cl.addWidget(self.ctx_detail_label)
        grid.addWidget(ctx_card, 2, 0)

        # --- Tile 6 (Row 2, Col 1): STRETCH & WATER GUARD ---
        break_card, bl = _make_card("STRETCH & WATER GUARD")
        bl.addLayout(self._make_toggle_row("stretch_guard_on", "Active break reminders"))

        int_row = QHBoxLayout()
        int_row.setSpacing(4)
        for mins in STRETCH_INTERVALS:
            btn = QPushButton(f"{mins}m")
            btn.setObjectName("ChipBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mins: self._on_stretch_interval_clicked(m))
            int_row.addWidget(btn)
            self._stretch_btns[mins] = btn
        bl.addLayout(int_row)

        self.streak_bar = QProgressBar()
        self.streak_bar.setObjectName("StreakBar")
        self.streak_bar.setTextVisible(False)
        self.streak_bar.setRange(0, 100)
        bl.addWidget(self.streak_bar)

        streak_foot = QHBoxLayout()
        self.streak_label = QLabel("Active streak: 0m / 50m")
        self.streak_label.setObjectName("Muted")
        streak_foot.addWidget(self.streak_label, 1)

        test_break_btn = QPushButton("Test")
        test_break_btn.setObjectName("ActionBtn")
        test_break_btn.setCursor(Qt.PointingHandCursor)
        test_break_btn.clicked.connect(
            lambda: self.aria.trigger_stretch_reminder(is_test=True)
        )
        streak_foot.addWidget(test_break_btn)
        bl.addLayout(streak_foot)
        bl.addStretch()
        grid.addWidget(break_card, 2, 1)

        root.addLayout(grid)

        # ------------------------------------------------------------------
        # 3. Footer Hint & Window Controls
        # ------------------------------------------------------------------
        footer = QHBoxLayout()
        footer.setSpacing(8)
        hint = QLabel("R-Click: Pin · Shift+Click: Focus · Shake: Dizzy · Scroll: Size · Mid: Cuddle")
        hint.setStyleSheet("color: #6b7280; font-size: 10px;")
        footer.addWidget(hint, 1)

        hide_btn = QPushButton("Hide")
        hide_btn.setObjectName("ActionBtn")
        hide_btn.setCursor(Qt.PointingHandCursor)
        hide_btn.clicked.connect(self.hide)

        quit_btn = QPushButton("Quit Aria")
        quit_btn.setObjectName("DangerBtn")
        quit_btn.setCursor(Qt.PointingHandCursor)
        quit_btn.clicked.connect(QApplication.quit)

        footer.addWidget(hide_btn)
        footer.addWidget(quit_btn)
        root.addLayout(footer)

        self.sync_from_aria()

    @staticmethod
    def _row_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("RowLabel")
        return lbl

    def _make_toggle_row(self, key: str, label: str, accent: str = "#f97316") -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._row_label(label), 1)
        sw = ToggleSwitch(checked=bool(self.aria.cfg.get(key, True)), accent=accent)
        sw.toggled.connect(lambda checked, k=key: self._on_switch_toggled(k, checked))
        self._switches[key] = sw
        row.addWidget(sw)
        return row

    # ------------------------------------------------------------------
    # Live Sync from Aria State
    # ------------------------------------------------------------------
    def sync_from_aria(self) -> None:
        self._syncing = True
        try:
            cfg = self.aria.cfg

            for key, sw in self._switches.items():
                sw.setCheckedInstant(bool(cfg.get(key, False)))

            cur_mood = self.aria.anim.mood
            for key, btn in self._mood_btns.items():
                btn.setChecked(key == cur_mood)

            cur_move = cfg["roam_mode"]
            for mode, btn in self._move_btns.items():
                btn.setChecked(mode == cur_move)

            ph = int(cfg["pet_height"])
            self.size_slider.setValue(ph)
            self.size_val.setText(f"{ph} px")

            ri = int(cfg["roam_interval"])
            self.roam_slider.setValue(ri)
            self.roam_val.setText(f"{ri} s")

            vol = int(cfg.get("voice_volume", 80))
            self.vol_slider.setValue(vol)
            self.vol_val.setText(f"{vol}%")

            cur_idle = int(cfg["auto_sleep_sec"])
            for sec, btn in self._idle_btns.items():
                btn.setChecked(sec == cur_idle)

            cur_min = int(cfg["stretch_interval_min"])
            for mins, btn in self._stretch_btns.items():
                btn.setChecked(mins == cur_min)

            guard = self.aria.stretch_guard
            self.streak_label.setText(guard.status_text())
            if guard.enabled and guard.interval_sec > 0:
                pct = int(min(100.0, (guard.active_sec / guard.interval_sec) * 100.0))
            else:
                pct = 0
            self.streak_bar.setValue(pct)

            self.beat_status_label.setText(self.aria.dance.status_text())

            # Eco Power Saver badge
            eco_on = self.aria.is_power_saver_active()
            self.eco_pill.setVisible(eco_on)

            # Time-of-day & Network pills
            period = self.aria.life.time_period_name()
            self.time_pill.setText(period)
            self.time_pill.setProperty(
                "tone", "cyan" if period == "Late Night" else "orange"
            )
            _repolish(self.time_pill)

            offline = self.aria.life.is_offline
            self.net_pill.setText("Offline" if offline else "Online")
            self.net_pill.setProperty("tone", "red" if offline else "green")
            _repolish(self.net_pill)

            # Vitals & Context strip
            snap = self.aria.latest_snap
            if snap.battery_pct is not None:
                bolt = "⚡" if snap.plugged else ("🍃" if eco_on else "")
                self.bat_pill.setText(f"Bat {snap.battery_pct}%{bolt}")
                bat_tone = (
                    "red" if (not snap.plugged and snap.battery_pct <= 20)
                    else "green" if (snap.plugged or eco_on)
                    else "neutral"
                )
            else:
                self.bat_pill.setText("AC Power")
                bat_tone = "neutral"
            self.bat_pill.setProperty("tone", bat_tone)
            _repolish(self.bat_pill)

            cpu_i = int(snap.cpu_pct)
            ram_i = int(snap.ram_pct)
            self.cpu_pill.setText(f"CPU {cpu_i}%")
            self.cpu_pill.setProperty("tone", "orange" if cpu_i >= 80 else "neutral")
            _repolish(self.cpu_pill)

            self.ram_pill.setText(f"RAM {ram_i}%")
            self.ram_pill.setProperty("tone", "orange" if ram_i >= 85 else "neutral")
            _repolish(self.ram_pill)

            if snap.music_playing:
                app_name = snap.media_app or "Music"
                self.media_pill.setText(f"♪ {app_name}")
                self.media_pill.setProperty("tone", "orange")
            else:
                self.media_pill.setText("No music")
                self.media_pill.setProperty("tone", "neutral")
            _repolish(self.media_pill)

            ctx_txt = self.aria.context.status_text()
            self.ctx_pill.setText(ctx_txt)
            ctx_tone = (
                "cyan" if ("Focus" in ctx_txt or "Study" in ctx_txt or "Flow" in ctx_txt)
                else "orange" if ("Lecture" in ctx_txt or "FS Video" in ctx_txt or "FS App" in ctx_txt)
                else "neutral"
            )
            self.ctx_pill.setProperty("tone", ctx_tone)
            _repolish(self.ctx_pill)
            self.ctx_detail_label.setText(ctx_txt)
            mic_txt = self.aria.talk.status_text()
            self.mic_pill.setText(mic_txt)
            mic_tone = (
                "cyan" if "Awake" in mic_txt
                else "green" if "Ready" in mic_txt
                else "red" if ("Error" in mic_txt or "No runtime" in mic_txt)
                else "neutral"
            )
            self.mic_pill.setProperty("tone", mic_tone)
            _repolish(self.mic_pill)

            is_sleep = cur_mood == "sleep"
            self.sleep_btn.setText("Wake Up" if is_sleep else "Sleep")
            mode_names = {"wander": "Free Roam", "perch": "Perching", "stay": "Pinned"}
            eco_suffix = " · Eco 15 FPS" if eco_on else ""
            self.status_label.setText(
                f"{cur_mood.capitalize()} · {mode_names.get(cur_move, 'Active')}{eco_suffix}"
            )

            logs = self.aria.activity_log[-3:][::-1]
            for i, lbl in enumerate(self.log_labels):
                if i < len(logs):
                    text = logs[i]
                    if len(text) > 39:
                        text = text[:38] + "…"
                    lbl.setText(text)
                    lbl.setStyleSheet(
                        "color: #e4e4e7; font-size: 10px;"
                        if i == 0
                        else "color: #71717a; font-size: 10px;"
                    )
                else:
                    lbl.setText("—")
                    lbl.setStyleSheet("color: #3f3f46; font-size: 10px;")
        finally:
            self._syncing = False

    # ------------------------------------------------------------------
    # Control Handlers
    # ------------------------------------------------------------------
    def _on_switch_toggled(self, key: str, checked: bool) -> None:
        if self._syncing:
            return
        self.aria.set_setting(key, checked)

    def _on_mood_clicked(self, mood: str) -> None:
        if self._syncing:
            return
        self.aria.set_mood(mood)

    def _on_move_clicked(self, mode: str) -> None:
        if self._syncing:
            return
        self.aria.set_roam_mode(mode)

    def _on_size_changed(self, val: int) -> None:
        self.size_val.setText(f"{val} px")
        if self._syncing:
            return
        self.aria.set_setting("pet_height", float(val), debounced=True)

    def _on_roam_changed(self, val: int) -> None:
        self.roam_val.setText(f"{val} s")
        if self._syncing:
            return
        self.aria.set_setting("roam_interval", float(val), debounced=True)

    def _on_vol_changed(self, val: int) -> None:
     self.vol_val.setText(f"{val}%")
     if self._syncing:
         return
     self.aria.set_setting("voice_volume", int(val), debounced=True)

    def _on_idle_clicked(self, sec: int) -> None:
        if self._syncing:
            return
        self.aria.set_setting("auto_sleep_sec", sec)

    def _on_stretch_interval_clicked(self, mins: int) -> None:
        if self._syncing:
            return
        self.aria.set_setting("stretch_interval_min", mins)

    def _test_speech(self) -> None:
        self.aria.trigger_wave(
            speech="Hey boss! Context, physics & ember hands online!"
        )

    def _toggle_sleep(self) -> None:
        if self.aria.anim.mood == "sleep":
            self.aria.wake_up("Woken from panel")
        else:
            self.aria.set_mood("sleep", log_note="Went to sleep")
