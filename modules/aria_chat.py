"""
Aria — Obsidian Glass Floating Chat Box
- Toggle anywhere with Ctrl + Alt + T (or tray menu); press Esc to hide.
- Styled to match Aria's dark Bento panel and Obsidian Glass speech bubble.
- Syncs automatically with AriaBrain (shows both typed and voice messages).
"""

from __future__ import annotations

from typing import List

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

CHAT_QSS = """
QFrame#ChatShell {
    background-color: rgba(14, 16, 23, 244);
    border: 1px solid #283044;
    border-radius: 14px;
    font-family: "Segoe UI";
}
QLabel#ChatTitle {
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
}
QLabel#ChatStatus {
    background-color: rgba(34, 197, 94, 0.14);
    border: 1px solid rgba(34, 197, 94, 0.40);
    border-radius: 8px;
    color: #86efac;
    font-size: 10px;
    font-weight: 600;
    padding: 2px 7px;
}
QLabel#ChatStatus[tone="cyan"] {
    background-color: rgba(34, 211, 238, 0.14);
    border-color: rgba(34, 211, 238, 0.45);
    color: #a5f3fc;
}
QLabel#ChatStatus[tone="orange"] {
    background-color: rgba(249, 115, 22, 0.16);
    border-color: rgba(249, 115, 22, 0.45);
    color: #fdba74;
}
QPushButton#IconBtn {
    background-color: #1a1f2d;
    border: 1px solid #2a3246;
    border-radius: 8px;
    color: #d4d4d8;
    font-size: 11px;
    font-weight: 600;
    padding: 4px 8px;
}
QPushButton#IconBtn:hover {
    background-color: #252c3f;
    border-color: #424d68;
}
QPushButton#SendBtn {
    background-color: #f97316;
    border: none;
    border-radius: 8px;
    color: #0b0d12;
    font-size: 11px;
    font-weight: 700;
    padding: 5px 11px;
}
QPushButton#SendBtn:hover {
    background-color: #fb923c;
}
QLineEdit#ChatInput {
    background-color: #141824;
    border: 1px solid #2a3246;
    border-radius: 9px;
    color: #f4f4f5;
    font-size: 12px;
    padding: 6px 10px;
}
QLineEdit#ChatInput:focus {
    border-color: #f97316;
}
QScrollArea#ChatScroll {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
}
QScrollBar::handle:vertical {
    background: #2b3246;
    border-radius: 3px;
    min-height: 20px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QLabel#UserBubble {
    background-color: rgba(249, 115, 22, 0.18);
    border: 1px solid rgba(249, 115, 22, 0.42);
    border-radius: 10px;
    color: #fff7ed;
    font-size: 11.5px;
    padding: 6px 10px;
}
QLabel#AriaBubble {
    background-color: #171b27;
    border: 1px solid #272e42;
    border-radius: 10px;
    color: #e4e4e7;
    font-size: 11.5px;
    padding: 6px 10px;
}
QLabel#MetaTag {
    color: #71717a;
    font-size: 9px;
}
"""


class AriaChatWindow(QWidget):
    """Compact frameless Obsidian Glass chat drawer linked to AriaBrain."""

    def __init__(self, aria, brain) -> None:
        super().__init__()
        self.aria = aria
        self.brain = brain
        self._drag_pos: QPoint | None = None
        self._msg_rows: List[QWidget] = []
        self._max_rows = 40

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(336, 360)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self.shell = QFrame()
        self.shell.setObjectName("ChatShell")
        self.shell.setStyleSheet(CHAT_QSS)
        outer.addWidget(self.shell)

        root = QVBoxLayout(self.shell)
        root.setContentsMargins(11, 9, 11, 10)
        root.setSpacing(8)

        # Header
        header = QHBoxLayout()
        header.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet("color: #f97316; font-size: 11px;")
        title = QLabel("Aria Chat")
        title.setObjectName("ChatTitle")

        self.status_pill = QLabel("Online")
        self.status_pill.setObjectName("ChatStatus")

        close_btn = QPushButton("×")
        close_btn.setObjectName("IconBtn")
        close_btn.setFixedSize(24, 22)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.hide)

        header.addWidget(dot)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.status_pill)
        header.addWidget(close_btn)
        root.addLayout(header)

        # Scrollable transcript
        self.scroll = QScrollArea()
        self.scroll.setObjectName("ChatScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.msg_container = QWidget()
        self.msg_container.setStyleSheet("background: transparent;")
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.setContentsMargins(2, 2, 4, 2)
        self.msg_layout.setSpacing(6)
        self.msg_layout.addStretch()

        self.scroll.setWidget(self.msg_container)
        root.addWidget(self.scroll, 1)

        # Input row
        input_row = QHBoxLayout()
        input_row.setSpacing(6)

        self.input_box = QLineEdit()
        self.input_box.setObjectName("ChatInput")
        self.input_box.setPlaceholderText("Type a command or chat with Aria...")
        self.input_box.returnPressed.connect(self._on_send)

        mic_btn = QPushButton("Mic")
        mic_btn.setObjectName("IconBtn")
        mic_btn.setToolTip("Speak to Aria (Ctrl+Alt+A)")
        mic_btn.setCursor(Qt.PointingHandCursor)
        mic_btn.clicked.connect(self.aria._on_hotkey_listen)

        send_btn = QPushButton("Send")
        send_btn.setObjectName("SendBtn")
        send_btn.setCursor(Qt.PointingHandCursor)
        send_btn.clicked.connect(self._on_send)

        input_row.addWidget(self.input_box, 1)
        input_row.addWidget(mic_btn)
        input_row.addWidget(send_btn)
        root.addLayout(input_row)

        # Hook into AriaBrain signals
        self.brain.input_received.connect(self._on_user_input)
        self.brain.reply_ready.connect(self._on_aria_reply)
        self.brain.thinking_changed.connect(self._on_thinking_changed)

        self._append_bubble(
            "Type any command (like 'focus mode', 'next track', 'set a timer for 5 min') or chat!",
            is_user=False,
            meta="ready",
        )

    def toggle_near_aria(self) -> None:
        if self.isVisible():
            self.hide()
            return
        self.refresh_status()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        ax = self.aria.x() + int(self.aria.center.x())
        ay = self.aria.y() + int(self.aria.center.y())

        # Place neatly to the left of Aria (or right if near the left edge)
        tx = ax - self.width() - 56
        if tx < screen.left() + 12:
            tx = ax + 56
        tx = max(screen.left() + 12, min(tx, screen.right() - self.width() - 12))
        ty = max(screen.top() + 12, min(ay - self.height() + 70, screen.bottom() - self.height() - 12))

        self.move(tx, ty)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input_box.setFocus()

    def refresh_status(self, thinking: bool = False) -> None:
        if thinking:
            text, tone = "Thinking...", "cyan"
        elif self.aria.talk.is_listening:
            text, tone = "Listening...", "cyan"
        elif self.brain.is_online():
            text, tone = "Online", "green"
        else:
            text, tone = "Offline", "orange"

        self.status_pill.setText(text)
        self.status_pill.setProperty("tone", tone)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)
        self.status_pill.update()

    def _on_send(self) -> None:
        text = self.input_box.text().strip()
        if not text:
            return
        self.input_box.clear()
        self.brain.process_text(text, source="chat")

    def _on_user_input(self, source: str, text: str) -> None:
        tag = "voice" if source == "voice" else "you"
        self._append_bubble(text, is_user=True, meta=tag)

    def _on_aria_reply(self, reply: str, backend: str, _source: str) -> None:
        self._append_bubble(reply, is_user=False, meta=backend)

    def _on_thinking_changed(self, active: bool) -> None:
        self.refresh_status(thinking=active)

    def _append_bubble(self, text: str, is_user: bool, meta: str = "") -> None:
        row_widget = QWidget()
        row_widget.setStyleSheet("background: transparent;")
        vlay = QVBoxLayout(row_widget)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(2)

        hlay = QHBoxLayout()
        hlay.setContentsMargins(0, 0, 0, 0)

        bubble = QLabel(text)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setMaximumWidth(235)
        bubble.setObjectName("UserBubble" if is_user else "AriaBubble")

        if is_user:
            hlay.addStretch()
            hlay.addWidget(bubble)
        else:
            hlay.addWidget(bubble)
            hlay.addStretch()

        vlay.addLayout(hlay)

        if meta:
            tag = QLabel(meta)
            tag.setObjectName("MetaTag")
            tag.setAlignment(Qt.AlignRight if is_user else Qt.AlignLeft)
            vlay.addWidget(tag)

        # Insert above the trailing stretch item
        idx = max(0, self.msg_layout.count() - 1)
        self.msg_layout.insertWidget(idx, row_widget)
        self._msg_rows.append(row_widget)

        while len(self._msg_rows) > self._max_rows:
            old = self._msg_rows.pop(0)
            self.msg_layout.removeWidget(old)
            old.deleteLater()

        QTimer.singleShot(
            10,
            lambda: self.scroll.verticalScrollBar().setValue(
                self.scroll.verticalScrollBar().maximum()
            ),
        )

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and event.position().y() <= 38:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        event.accept()