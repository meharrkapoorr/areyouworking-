"""Non-modal alert, generated siren and macOS foreground activation."""

from array import array
from ctypes import CDLL, CFUNCTYPE, POINTER, Structure, byref, c_int32, c_uint32, c_void_p
import math
from pathlib import Path
import sys
import wave

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QCursor
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget


def create_siren(path: Path) -> None:
    rate = 22050
    samples = array("h")
    phase = 0.0
    for index in range(round(rate * 1.55)):
        t = index / rate
        sweep = 0.5 - 0.5 * math.cos(2 * math.pi * t / 0.62)
        phase += 2 * math.pi * (490 + 430 * sweep) / rate
        fade = min(1.0, t / 0.04, (1.42 - t) / 0.08)
        samples.append(round(12500 * max(0.0, fade) * (math.sin(phase) + 0.16 * math.sin(2 * phase))))
    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(samples.tobytes())


def _code(value: bytes) -> int:
    return int.from_bytes(value, "big")


class EventType(Structure):
    _fields_ = [("event_class", c_uint32), ("event_kind", c_uint32)]


class HotKeyID(Structure):
    _fields_ = [("signature", c_uint32), ("identifier", c_uint32)]


EventHandler = CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
HOTKEY_SIGNATURE = _code(b"LKIN")
CARBON = "/System/Library/Frameworks/Carbon.framework/Carbon"
HITOOLBOX = "/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/HIToolbox"


class MacHotkey(QObject):
    pressed = Signal()

    def __init__(self):
        super().__init__()
        self.available = False
        self.handler = c_void_p()
        self.hotkey = c_void_p()
        if sys.platform != "darwin":
            return
        try:
            try:
                self.carbon = CDLL(HITOOLBOX)
            except OSError:
                self.carbon = CDLL(CARBON)
            self._register()
        except (AttributeError, OSError):
            self.close()

    def _register(self) -> None:
        carbon = self.carbon
        carbon.GetApplicationEventTarget.restype = c_void_p
        carbon.GetEventParameter.argtypes = [
            c_void_p, c_uint32, c_uint32, c_void_p, c_uint32, c_void_p, c_void_p,
        ]
        carbon.InstallEventHandler.argtypes = [
            c_void_p, EventHandler, c_uint32, POINTER(EventType), c_void_p, POINTER(c_void_p),
        ]
        carbon.RegisterEventHotKey.argtypes = [
            c_uint32, c_uint32, HotKeyID, c_void_p, c_uint32, POINTER(c_void_p),
        ]
        carbon.RemoveEventHandler.argtypes = [c_void_p]
        carbon.UnregisterEventHotKey.argtypes = [c_void_p]
        self.callback = EventHandler(self._receive)
        event = EventType(_code(b"keyb"), 5)
        target = carbon.GetApplicationEventTarget()
        if carbon.InstallEventHandler(target, self.callback, 1, byref(event), None, byref(self.handler)) != 0:
            return
        # ANSI 9 physical key, Command + Shift. Carbon registers this single chord.
        options = (1 << 8) | (1 << 9)
        result = carbon.RegisterEventHotKey(25, options, HotKeyID(HOTKEY_SIGNATURE, 1), target, 0, byref(self.hotkey))
        self.available = result == 0
        if not self.available:
            self.close()

    def _receive(self, next_handler, event, user_data) -> int:
        key = HotKeyID()
        result = self.carbon.GetEventParameter(
            event, _code(b"----"), _code(b"hkid"), None, 8, None, byref(key)
        )
        if result == 0 and key.signature == HOTKEY_SIGNATURE and key.identifier == 1:
            self.pressed.emit()
            return 0
        return -9874  # eventNotHandledErr

    def close(self) -> None:
        if self.hotkey:
            self.carbon.UnregisterEventHotKey(self.hotkey)
            self.hotkey = c_void_p()
        if self.handler:
            self.carbon.RemoveEventHandler(self.handler)
            self.handler = c_void_p()
        self.available = False


class AlertPopup(QWidget):
    silence = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("LOCK IN alert")
        if sys.platform == "darwin":
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setStyleSheet("""
            AlertPopup { background: #000; border: 2px solid #ff303f; }
            QLabel#command { color: #ff303f; font-size: 82px; font-weight: 900; }
            QLabel { color: #e8e6e7; font-size: 15px; }
            QPushButton { color: #f9eeef; background: #260b0d; border: 1px solid #6c252b;
                          padding: 9px 15px; border-radius: 7px; }
            QPushButton:hover { background: #481418; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(42, 28, 42, 30)
        layout.setSpacing(13)
        command = QLabel("LOCK IN.")
        command.setObjectName("command")
        self.reason = QLabel()
        self.silence_button = QPushButton("Silence alarm")
        self.silence_button.clicked.connect(self.silence)
        layout.addWidget(command, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.reason, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.silence_button, 0, Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(520, 245)

    def show_centered(self) -> None:
        self.adjustSize()
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen:
            self.move(screen.availableGeometry().center() - self.rect().center())
        self.show()
        # Qt's Cocoa platform plugin also activates the application when raising this window.
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.silence.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.silence.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class AlertOutput:
    def __init__(self, siren: Path):
        self.popup = AlertPopup()
        self.sound = QSoundEffect()
        self.sound.setSource(QUrl.fromLocalFile(str(siren)))
        self.sound.setLoopCount(QSoundEffect.Loop.Infinite.value)
        self.play_requested = False
        self.sound.statusChanged.connect(self._sync_audio)

    def _sync_audio(self) -> None:
        if self.play_requested and self.sound.status() is QSoundEffect.Status.Ready:
            if not self.sound.isPlaying():
                self.sound.play()
        elif self.sound.isPlaying():
            self.sound.stop()

    def set(self, cause: str | None, muted: bool, settings) -> None:
        if cause and settings.popup_alerts:
            self.popup.reason.setText(f"{cause} · Return to your study area")
            self.popup.silence_button.setEnabled(not muted and settings.audio_alerts)
            self.popup.silence_button.setText("Alarm silenced" if muted else "Silence alarm")
            if not self.popup.isVisible():
                self.popup.show_centered()
        elif self.popup.isVisible():
            self.popup.hide()
        self.sound.setVolume(settings.alarm_volume / 100)
        self.play_requested = bool(cause and not muted and settings.audio_alerts and settings.alarm_volume)
        self._sync_audio()
