"""Qt application and monitoring lifecycle."""

from dataclasses import replace
from pathlib import Path
import signal
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import (
    QApplication, QFrame, QLabel, QMainWindow, QMenu, QMessageBox, QScrollArea,
    QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget,
)

from .alerts import AlertOutput, MacHotkey, create_siren
from .assets import MODEL
from .attention import Attention, PHONE_MAX_GAP, PhoneGate, Reading
from .config import Settings, data_dir, load_settings, save_settings
from .gaze import Classifier, State, load_calibration, save_calibration
from .pipeline import FRAME_MAX_AGE, Output, Pipeline
from .storage import SessionLog, new_session
from .views import CalibrationDialog, Dashboard, HistoryPage, SettingsPage, THEME

START_TIMEOUT = 16.0
WORKER_TIMEOUT = 5.0
CHECKPOINT_INTERVAL = 12.0


def app_icon() -> QIcon:
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#fd505e"), 4))
    painter.drawRoundedRect(5, 5, 38, 38, 11, 11)
    painter.drawLine(17, 15, 17, 32)
    painter.drawLine(17, 32, 30, 32)
    painter.drawLine(30, 15, 30, 24)
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    def __init__(self, folder: Path, siren: Path):
        super().__init__()
        self.folder = folder
        self.calibration_path = folder / "calibration.json"
        warnings = []
        try:
            self.settings = load_settings(folder)
        except (OSError, ValueError) as error:
            self.settings = Settings()
            warnings.append(f"Using default settings. {error}")
        try:
            self.calibrated = load_calibration(self.calibration_path)
        except (OSError, ValueError, TypeError, OverflowError) as error:
            self.calibrated = {}
            warnings.append(f"Calibration needs to be repeated. {error}")
        try:
            self.log = SessionLog(folder / "sessions.sqlite3")
        except sqlite3.Error as error:
            self.log = None
            warnings.append(f"Session storage is unavailable. {error}")
        self.pending_saves = {}
        self.next_save = monotonic() + CHECKPOINT_INTERVAL
        self.session = None
        self.attention: Attention | None = None
        self.classifier: Classifier | None = None
        self.phone = PhoneGate(self.settings.phone_seconds)
        self.pipeline: Pipeline | None = None
        self.retiring: Pipeline | None = None
        self.closed_at = 0.0
        self.calibration: CalibrationDialog | None = None
        self.after_calibration: str | None = None
        self.mode = "idle"
        self.opened = 0.0
        self.latest_gaze = None
        self.gaze_state = State.UNCERTAIN
        self.latest_reading: Reading | None = None
        self.quitting = False

        self.setWindowTitle("LOCK IN")
        self.setWindowIcon(app_icon())
        self.resize(760, 694)
        self.setMinimumSize(610, 550)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(25, 20, 25, 16)
        title = QLabel("LOCK IN")
        title.setStyleSheet("font-size: 32px; font-weight: 900; letter-spacing: 2px;")
        layout.addWidget(title)
        self.tabs = QTabWidget()
        self.dashboard = Dashboard()
        self.monitor_tab = QScrollArea()
        self.monitor_tab.setFrameShape(QFrame.Shape.NoFrame)
        self.monitor_tab.setWidgetResizable(True)
        self.monitor_tab.setWidget(self.dashboard)
        self.history = HistoryPage(self.log)
        self.preferences = SettingsPage(self.settings)
        self.tabs.addTab(self.monitor_tab, "Monitor")
        self.tabs.addTab(self.history, "Analytics")
        self.tabs.addTab(self.preferences, "Settings")
        self.tabs.currentChanged.connect(self.tab_changed)
        layout.addWidget(self.tabs)
        self.setCentralWidget(content)

        self.alarm = AlertOutput(siren)
        self.alarm.popup.silence.connect(self.mute)
        self.test_sound = QSoundEffect(self)
        self.test_sound.setSource(QUrl.fromLocalFile(str(siren)))
        self.preferences.test.connect(self.test_siren)
        self.hotkey = MacHotkey()
        self.hotkey.pressed.connect(self.mute)
        if not self.hotkey.available:
            self.shortcut = QShortcut(QKeySequence("Ctrl+Shift+9"), self)
            self.shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            self.shortcut.activated.connect(self.mute)
        shortcut = "⌘⇧9 to silence" if sys.platform == "darwin" else "Ctrl+Shift+9 to silence"
        if not self.hotkey.available:
            shortcut += " while LOCK IN is active"
        self.dashboard.shortcut.setText(shortcut + " · Esc also silences the popup")

        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("LOCK IN")
        self.tray_menu = QMenu(self)
        self.tray_menu.addAction("Show LOCK IN", self.show_window)
        self.tray_start = self.tray_menu.addAction("Start monitoring", self.start)
        self.tray_break = self.tray_menu.addAction("Take a break", self.toggle_break)
        self.tray_stop = self.tray_menu.addAction("Stop monitoring", self.stop)
        self.tray_mute = self.tray_menu.addAction("Silence alarm", self.mute)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Quit LOCK IN", self.quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.sync_tray()

        self.dashboard.start.clicked.connect(self.start)
        self.dashboard.stop.clicked.connect(self.stop)
        self.dashboard.pause.clicked.connect(self.toggle_break)
        self.dashboard.calibrate.clicked.connect(self.calibrate)
        self.dashboard.mute.clicked.connect(self.mute)
        self.preferences.changed.connect(self.apply_settings)
        self.dashboard.show_notice(" ".join(warnings))
        self.set_mode("idle")
        self.timer = QTimer(self, interval=65)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        idle = mode == "idle"
        paused = mode == "break"
        self.dashboard.start.setEnabled(idle)
        self.dashboard.stop.setEnabled(self.session is not None and mode != "calibrating")
        self.dashboard.pause.setEnabled(mode in ("monitoring", "starting", "break"))
        self.dashboard.pause.setText("Resume" if paused else "Take a break")
        self.dashboard.calibrate.setEnabled(mode != "calibrating")
        self.preferences.save.setEnabled(idle or paused)
        self.tray_start.setEnabled(idle)
        self.tray_stop.setEnabled(self.session is not None and mode != "calibrating")
        self.tray_break.setEnabled(self.dashboard.pause.isEnabled())
        self.tray_break.setText(self.dashboard.pause.text())
        if mode != "monitoring":
            self.dashboard.show_timer(0.0, self.settings.gaze_seconds)
            self.dashboard.preview(None, False)
            self.dashboard.mute.setEnabled(False)
            self.tray_mute.setEnabled(False)
            self.alarm.set(None, False, self.settings)
        if idle:
            detail = "Start a study session." if self.calibrated else "Calibrate your screen and study area to get started."
            self.dashboard.render_status("Ready", detail)
        elif paused:
            self.dashboard.render_status("On break", "Camera and alerts are paused. Resume when you’re ready.", "#efc17a")
        elif mode == "calibrating":
            self.dashboard.render_status("Calibrating", "Follow the prompts to set your study area.")
        elif mode == "starting":
            self.dashboard.render_status("Starting camera", "Waiting for face tracking and phone detection.")

    def tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.history:
            self.save_session(False)
            self.history.refresh()

    def sync_tray(self) -> None:
        self.tray.setVisible(QSystemTrayIcon.isSystemTrayAvailable() and (self.settings.menu_bar or self.settings.notifications))

    def tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def apply_settings(self, settings: Settings) -> None:
        if self.mode not in ("idle", "break"):
            return
        try:
            save_settings(self.folder, settings)
        except OSError as error:
            self.preferences.notice.setText(f"Could not save settings. {error}")
            return
        self.settings = settings
        if self.attention is not None:
            self.attention.settings = settings
        self.sync_tray()
        self.preferences.notice.setText("Settings saved.")

    def test_siren(self) -> None:
        if self.latest_reading and self.latest_reading.alert:
            return
        if self.test_sound.status() is not QSoundEffect.Status.Ready:
            self.preferences.notice.setText("Siren unavailable. Check the active sound output.")
            return
        self.test_sound.setVolume(self.preferences.values().alarm_volume / 100)
        self.test_sound.play()

    def start(self) -> None:
        if self.mode != "idle":
            return
        self.tabs.setCurrentWidget(self.monitor_tab)
        self.dashboard.show_notice("")
        if not MODEL.is_file():
            self.dashboard.show_notice(
                "Phone model missing. From the LOCK IN folder, run "
                ".venv/bin/python -m lockin.assets, then click Start monitoring."
            )
            return
        if not self.calibrated:
            self.open_calibration("start")
            return
        self.session = new_session()
        self.attention = Attention(self.settings)
        self.dashboard.show_totals(self.attention.totals)
        self.begin_monitoring()

    def begin_monitoring(self) -> None:
        self.classifier = Classifier(self.calibrated)
        self.phone = PhoneGate(self.settings.phone_seconds)
        self.latest_reading = None
        self.latest_gaze = None
        self.gaze_state = State.UNCERTAIN
        self.set_mode("starting")

    def close_pipeline(self) -> None:
        if self.pipeline is not None:
            self.pipeline.stop()
            self.retiring = self.pipeline
            self.closed_at = monotonic()
            self.pipeline = None

    def stop(self) -> None:
        if self.mode in ("idle", "calibrating"):
            return
        self.close_pipeline()
        if self.attention is not None:
            self.attention.pause(monotonic())
            self.dashboard.show_totals(self.attention.totals)
        self.save_session(True)
        self.attention = None
        self.session = None
        self.latest_reading = None
        self.set_mode("idle")
        self.history.refresh()

    def toggle_break(self) -> None:
        if self.mode in ("monitoring", "starting"):
            self.close_pipeline()
            self.attention.pause(monotonic())
            self.latest_reading = None
            self.dashboard.show_totals(self.attention.totals)
            self.save_session(False)
            self.set_mode("break")
        elif self.mode == "break":
            self.begin_monitoring()

    def calibrate(self) -> None:
        if self.mode in ("starting", "monitoring"):
            self.toggle_break()
            self.open_calibration("resume")
        elif self.mode in ("idle", "break"):
            self.open_calibration(None)

    def open_calibration(self, after: str | None) -> None:
        self.after_calibration = after
        self.calibration = CalibrationDialog(self)
        self.calibration.finished.connect(self.calibration_finished)
        self.set_mode("calibrating")
        self.calibration.open()

    def calibration_finished(self, result: int) -> None:
        dialog, self.calibration = self.calibration, None
        self.close_pipeline()
        if result and dialog is not None:
            try:
                save_calibration(self.calibration_path, dialog.points)
                self.calibrated = dialog.points.copy()
                self.dashboard.show_notice("")
            except OSError as error:
                result = 0
                self.dashboard.show_notice(f"Could not save calibration. {error}")
        if dialog is not None:
            dialog.deleteLater()
        planned, self.after_calibration = self.after_calibration, None
        self.set_mode("break" if self.session else "idle")
        if not self.quitting and planned == "resume" and self.calibrated:
            self.begin_monitoring()
        elif not self.quitting and planned == "start" and result:
            self.start()

    def mute(self) -> None:
        self.test_sound.stop()
        if self.attention is not None and self.attention.alert:
            self.attention.silence()
            self.alarm.set(self.attention.alert, True, self.settings)
            self.dashboard.mute.setEnabled(False)
            self.tray_mute.setEnabled(False)

    def save_session(self, finished: bool) -> None:
        if not self.log:
            return
        if self.session and self.attention and self.attention.totals.study > 0:
            key, start = self.session
            self.pending_saves[key] = (start, replace(self.attention.totals), finished)
        for key, (start, totals, ended) in tuple(self.pending_saves.items()):
            try:
                self.log.save(key, start, totals, ended)
                del self.pending_saves[key]
            except sqlite3.Error as error:
                self.dashboard.show_notice(f"Could not save the session. LOCK IN will retry. {error}")
                break

    def tick(self) -> None:
        now = monotonic()
        if now >= self.next_save:
            self.save_session(False)
            self.next_save = now + CHECKPOINT_INTERVAL
        if self.retiring is not None and self.retiring.finished():
            self.retiring = None
        if self.mode not in ("starting", "monitoring", "calibrating"):
            return
        if self.pipeline is None:
            if self.retiring is not None:
                if now - self.closed_at > WORKER_TIMEOUT:
                    self.abort_pipeline("The camera is still closing. Quit and reopen LOCK IN if the webcam remains busy.")
                return
            self.pipeline = Pipeline(self.settings, None if self.mode == "calibrating" else MODEL)
            self.opened = now
            self.pipeline.start()
            return

        preview = (
            self.mode != "calibrating" and self.settings.webcam_preview
            and self.isVisible() and self.tabs.currentWidget() is self.monitor_tab
        )
        output = self.pipeline.drain(preview)
        error = self.pipeline_error(output, now)
        if error:
            self.abort_pipeline(error)
            return
        if self.calibration is not None:
            if output.gaze is not None:
                self.calibration.observe(output.gaze, now)
            return

        self.dashboard.preview(output.preview, preview)
        if output.gaze is not None and (self.latest_gaze is None or output.gaze.stamp > self.latest_gaze.stamp):
            self.latest_gaze = output.gaze
            self.gaze_state = self.classifier.classify(output.gaze.measurement, output.gaze.stamp)
        if self.mode == "starting":
            if self.latest_gaze is None or self.phone.last_sample is None:
                return
            self.set_mode("monitoring")
        self.update_attention(now)

    def abort_pipeline(self, error: str) -> None:
        if self.calibration is not None:
            self.after_calibration = None
            self.calibration.reject()
        else:
            self.stop()
        self.dashboard.show_notice(error)

    def pipeline_error(self, output: Output, now: float) -> str | None:
        if output.error:
            return output.error
        if output.gaze is None and now - self.opened > START_TIMEOUT:
            return "The webcam or face tracker did not start. Check camera permissions and try again."
        if output.gaze is not None and now - output.gaze.stamp > WORKER_TIMEOUT:
            return "Webcam tracking stopped. Restart monitoring to reconnect the camera."
        if self.mode != "calibrating":
            for stamp, positive in output.phone:
                if now - stamp <= PHONE_MAX_GAP:
                    self.phone.observe(stamp, positive)
            if self.phone.last_sample is None and now - self.opened > START_TIMEOUT:
                return "Phone detection did not start. Reinstall the model and try again."
            if self.phone.last_sample is not None and now - self.phone.last_sample > WORKER_TIMEOUT:
                return "Phone detection stopped responding. Start monitoring again."
        return None

    def update_attention(self, now: float) -> None:
        gaze_fresh = self.latest_gaze is not None and now - self.latest_gaze.stamp <= FRAME_MAX_AGE
        state = self.gaze_state if gaze_fresh else State.UNCERTAIN
        found, pending, phone_time = self.phone.status(now)
        phone_fresh = self.phone.last_sample is not None and now - self.phone.last_sample <= PHONE_MAX_GAP
        old = self.latest_reading
        reading = self.attention.update(now, state, found, pending, phone_time, phone_fresh)
        self.latest_reading = reading
        self.alarm.set(reading.alert, reading.muted, self.settings)
        if reading.alert and (old is None or not old.alert) and self.settings.notifications and self.tray.isVisible():
            self.tray.showMessage("LOCK IN", reading.alert, self.windowIcon(), 3500)
        self.dashboard.mute.setEnabled(bool(reading.alert and not reading.muted and self.settings.audio_alerts))
        self.tray_mute.setEnabled(self.dashboard.mute.isEnabled())
        self.dashboard.show_totals(reading.totals)
        self.dashboard.show_timer(reading.distraction_seconds, self.settings.phone_seconds if pending else self.settings.gaze_seconds)
        detail = {
            State.FOCUSED: "Within your calibrated study area.",
            State.DISTRACTED: "Gaze is outside your study area.",
            State.PHONE: "Put the phone out of view and return to your work.",
            State.UNCERTAIN: "Hold steady or improve the light.",
            State.AWAY: "No face in view." if self.settings.away_alerts else "No face in view. Away alerts are off.",
        }[reading.state]
        if reading.phone_pending:
            detail = "Checking for a phone…"
        elif reading.alert and reading.recovery_seconds > 0:
            remaining = max(0, self.settings.recovery_seconds - reading.recovery_seconds)
            detail = f"Stay focused for {remaining:.1f} s to clear the alert."
        elif reading.state is State.UNCERTAIN and gaze_fresh and self.latest_gaze.measurement.gaze is None:
            detail = self.latest_gaze.measurement.quality.value + "."
        colors = {
            State.FOCUSED: "#8de5b7", State.DISTRACTED: "#ff838b", State.PHONE: "#ff6673",
            State.AWAY: "#efc17a", State.UNCERTAIN: "#c1c4ce",
        }
        self.dashboard.render_status(reading.state.value, detail, colors[reading.state])

    def closeEvent(self, event) -> None:
        if self.tray.isVisible() and not self.quitting:
            self.hide()
        else:
            self.quit()
        event.ignore()

    def quit(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        if self.calibration is not None:
            self.calibration.reject()
        self.stop()
        self.close_pipeline()
        self.timer.stop()
        self.test_sound.stop()
        self.hotkey.close()
        self.tray.hide()
        self.hide()
        deadline = monotonic() + 3.0

        def finish():
            if self.retiring is None or self.retiring.finished() or monotonic() >= deadline:
                QApplication.quit()
            else:
                QTimer.singleShot(50, finish)

        finish()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LOCK IN")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(THEME)
    folder = data_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with TemporaryDirectory(prefix="lockin-siren-") as temp:
            siren = Path(temp) / "siren.wav"
            create_siren(siren)
            window = MainWindow(folder, siren)
            signal.signal(signal.SIGINT, lambda *_: window.quit())
            signal.signal(signal.SIGTERM, lambda *_: window.quit())
            window.show()
            return app.exec()
    except OSError as error:
        QMessageBox.critical(None, "LOCK IN setup error", str(error))
        return 1
