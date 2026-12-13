"""Dark desktop interface and calibration flow."""

from dataclasses import asdict
from datetime import date
from pathlib import Path
import sqlite3
from time import monotonic

import cv2
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDateEdit, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from .attention import Totals
from .config import LIMITS, Settings
from .gaze import CALIBRATION_STEPS, Gaze, PRODUCTIVE, Quality, distance, robust_sample
from .pipeline import Frame, Sample
from .storage import SessionLog, week_bounds

THEME = """
QWidget { background: #111316; color: #f0f1f3; font-size: 13px; }
QLabel { background: transparent; }
QLabel[tone="muted"] { color: #a8abb4; }
QLabel[tone="error"] { color: #ff838b; }
QLabel[title="true"] { font-size: 27px; font-weight: 700; }
QLabel[metric="true"] { font-size: 25px; font-weight: 650; }
QFrame[card="true"] { background: #191c21; border: 1px solid #2c3038; border-radius: 10px; }
QTabWidget::pane { border: 0; border-top: 1px solid #292d34; }
QTabBar::tab { background: #111316; padding: 9px 20px; color: #aeb1bc; }
QTabBar::tab:selected { color: #f5f5f6; border-bottom: 2px solid #ff535e; }
QTabBar::tab:hover { color: #fff; }
QPushButton { background: #242830; border: 1px solid #373d49; border-radius: 7px; padding: 8px 13px; }
QPushButton:hover { background: #303642; }
QPushButton:disabled { background: #1a1d22; color: #777d87; border-color: #272c35; }
QPushButton[primary="true"] { background: #fd505e; color: #1c0a0d; font-weight: 750; border-color: #fd505e; }
QPushButton[primary="true"]:hover { background: #ff7280; }
QPushButton[primary="true"]:disabled { background: #35262b; color: #a08085; border-color: #493338; }
QLabel#camera { color: #a8abb4; background: #101216; border: 1px solid #2c3038; border-radius: 7px; }
QSpinBox, QDoubleSpinBox, QDateEdit { background: #191c21; border: 1px solid #373d49;
                                      border-radius: 5px; padding: 5px; min-height: 19px; }
QGroupBox { border: 1px solid #2c3038; border-radius: 8px; margin-top: 12px; padding: 15px 10px 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #b9bbc4; }
QProgressBar { background: #292e37; border: 0; border-radius: 3px; min-height: 6px; max-height: 6px; }
QProgressBar::chunk { background: #fd505e; border-radius: 3px; }
QScrollBar:vertical { background: #111316; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #474b55; border-radius: 3px; min-height: 24px; margin: 1px 2px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


def label(text: str, property_name: str = "", value=True) -> QLabel:
    widget = QLabel(text)
    if property_name:
        widget.setProperty(property_name, value)
    return widget


def duration(seconds: float) -> str:
    hours, left = divmod(max(0, int(seconds + 1e-7)), 3600)
    minutes, seconds = divmod(left, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"


def percent(totals: Totals) -> str:
    score = totals.focus_percentage
    return "—" if score is None else f"{score:.0f}%"


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 13, 16, 13)
    return frame, layout


class FocusRing(QWidget):
    def __init__(self):
        super().__init__()
        self.value: float | None = None
        self.setFixedSize(95, 95)
        self.setAccessibleName("Focus percentage")

    def set_percent(self, value: float | None) -> None:
        if value != self.value:
            self.value = value
            self.setAccessibleDescription("No study time" if value is None else f"{value:.0f} percent")
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = self.rect().adjusted(6, 6, -6, -6)
        painter.setPen(QPen(QColor("#343944"), 6))
        painter.drawEllipse(ring)
        if self.value:
            pen = QPen(QColor("#8de5b7"), 6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(ring, 90 * 16, -round(360 * 16 * self.value / 100))
        painter.setFont(QFont(painter.font().family(), 17, QFont.Weight.Bold))
        painter.setPen(QColor("#f2f4f5"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "—" if self.value is None else f"{self.value:.0f}%")


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 15, 0, 0)
        layout.setSpacing(12)
        actions = QHBoxLayout()
        self.start = QPushButton("Start monitoring")
        self.start.setProperty("primary", True)
        self.stop = QPushButton("Stop")
        self.pause = QPushButton("Take a break")
        self.calibrate = QPushButton("Calibrate")
        self.mute = QPushButton("Silence")
        for button in (self.start, self.stop, self.pause, self.calibrate, self.mute):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)

        status_card, status_layout = card()
        status_card.setMinimumHeight(168)
        status_row = QHBoxLayout()
        info = QVBoxLayout()
        info.addWidget(label("Attention", "tone", "muted"))
        self.status = label("Ready", "title")
        self.status.setWordWrap(True)
        info.addWidget(self.status)
        self.detail = label("", "tone", "muted")
        self.detail.setWordWrap(True)
        info.addWidget(self.detail)
        status_row.addLayout(info, 1)
        focus = QVBoxLayout()
        focus.setSpacing(3)
        self.ring = FocusRing()
        focus.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)
        focus.addWidget(label("Focus percentage", "tone", "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        status_row.addLayout(focus)
        status_layout.addLayout(status_row)
        timer = QHBoxLayout()
        timer.addWidget(label("Distraction timer", "tone", "muted"))
        self.distraction_timer = label("0.0 s")
        timer.addStretch()
        timer.addWidget(self.distraction_timer)
        status_layout.addLayout(timer)
        self.timer_bar = QProgressBar()
        self.timer_bar.setTextVisible(False)
        self.timer_bar.setRange(0, 100)
        self.timer_bar.setValue(0)
        self.timer_bar.setAccessibleName("Distraction threshold progress")
        status_layout.addWidget(self.timer_bar)
        layout.addWidget(status_card)

        stats = QGridLayout()
        stats.setHorizontalSpacing(10)
        stats.setVerticalSpacing(9)
        self.metrics = {}
        for index, (key, caption) in enumerate((
            ("study", "Study time"), ("focused", "Focused time"), ("distracted", "Distracted time"),
            ("distractions", "Distractions"), ("phones", "Phone detections"), ("longest_focus", "Longest focus"),
        )):
            frame, pane = card()
            pane.addWidget(label(caption, "tone", "muted"))
            self.metrics[key] = label("—", "metric")
            pane.addWidget(self.metrics[key])
            stats.addWidget(frame, index // 3, index % 3)
            stats.setColumnStretch(index % 3, 1)
        layout.addLayout(stats)
        self.camera = QLabel("Camera preview")
        self.camera.setObjectName("camera")
        self.camera.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.camera.setFixedHeight(156)
        self.camera.hide()
        layout.addWidget(self.camera)
        self.notice = label("", "tone", "error")
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.shortcut = label("", "tone", "muted")
        layout.addWidget(self.shortcut)
        layout.addStretch()
        self.preview_stamp = -1.0
        self.show_totals(Totals())

    def render_status(self, status: str, detail: str, color: str = "#f0f1f3") -> None:
        if self.status.text() != status:
            self.status.setText(status)
        if self.status.property("statusColor") != color:
            self.status.setProperty("statusColor", color)
            self.status.setStyleSheet(f"color: {color};")
        if self.detail.text() != detail:
            self.detail.setText(detail)

    def show_totals(self, totals: Totals) -> None:
        for key, widget in self.metrics.items():
            value = getattr(totals, key)
            formatted = str(value) if isinstance(value, int) else duration(value)
            if formatted != widget.text():
                widget.setText(formatted)
        self.ring.set_percent(totals.focus_percentage)

    def show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def show_timer(self, seconds: float, target: float) -> None:
        self.distraction_timer.setText(f"{seconds:.1f} s")
        self.timer_bar.setValue(min(100, round(seconds / target * 100)))

    def preview(self, frame: Frame | None, enabled: bool) -> None:
        self.camera.setVisible(enabled)
        if not enabled or frame is None:
            self.preview_stamp = -1.0
            if not self.camera.pixmap().isNull():
                self.camera.clear()
            if enabled:
                self.camera.setText("Camera preview")
            return
        if frame.stamp == self.preview_stamp:
            return
        self.preview_stamp = frame.stamp
        pixels = cv2.flip(cv2.cvtColor(frame.image, cv2.COLOR_BGR2RGB), 1)
        height, width = pixels.shape[:2]
        image = QImage(pixels.data, width, height, pixels.strides[0], QImage.Format.Format_RGB888)
        self.camera.setPixmap(QPixmap.fromImage(image).scaled(
            self.camera.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        ))


class SettingsPage(QScrollArea):
    changed = Signal(object)
    test = Signal()

    def __init__(self, settings: Settings):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 12, 14, 10)
        self.widgets = {}
        self.notice = label("Save changes while monitoring is stopped or on break.", "tone", "muted")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        groups = {
            "Detection": (
                ("gaze_seconds", "Gaze distraction delay"), ("phone_seconds", "Phone confirmation time"),
                ("recovery_seconds", "Focus recovery time"), ("phone_confidence", "Phone confidence"),
                ("camera_fps", "Camera frame rate"), ("away_alerts", "Alert when away from the desk"),
                ("webcam_preview", "Show live webcam preview"),
            ),
            "Alerts and menu bar": (
                ("alarm_volume", "Siren volume"), ("popup_alerts", "Show the LOCK IN popup"),
                ("audio_alerts", "Play the siren"), ("menu_bar", "Show the menu bar icon"),
                ("notifications", "Show system notifications"),
            ),
        }
        for title, options in groups.items():
            group = QGroupBox(title)
            form = QFormLayout(group)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
            for key, caption in options:
                value = getattr(settings, key)
                if isinstance(value, bool):
                    field = QCheckBox(caption)
                    field.setChecked(value)
                    form.addRow(field)
                else:
                    multiplier = 100 if key == "phone_confidence" else 1
                    low, high = LIMITS[key]
                    if key.endswith("_seconds"):
                        field = QDoubleSpinBox()
                        field.setRange(low, high)
                        field.setDecimals(1)
                        field.setSingleStep(0.5)
                        field.setValue(value)
                    else:
                        field = QSpinBox()
                        field.setRange(round(low * multiplier), round(high * multiplier))
                        field.setValue(round(value * multiplier))
                    suffix = " s" if key.endswith("_seconds") else " FPS" if key == "camera_fps" else "%"
                    field.setSuffix(suffix)
                    form.addRow(caption, field)
                self.widgets[key] = field
            layout.addWidget(group)
        actions = QHBoxLayout()
        self.save = QPushButton("Save settings")
        self.save.setProperty("primary", True)
        self.save.clicked.connect(lambda: self.changed.emit(self.values()))
        test = QPushButton("Test siren")
        test.clicked.connect(self.test)
        actions.addWidget(self.save)
        actions.addWidget(test)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()
        self.setWidget(body)

    def values(self) -> Settings:
        values = asdict(Settings())
        for key, widget in self.widgets.items():
            value = widget.isChecked() if isinstance(widget, QCheckBox) else widget.value()
            values[key] = value / 100 if key == "phone_confidence" else value
        return Settings(**values)


class HistoryPage(QWidget):
    def __init__(self, log: SessionLog | None):
        super().__init__()
        self.log = log
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 15, 0, 0)
        toolbar = QHBoxLayout()
        toolbar.addWidget(label("Summary date"))
        self.date = QDateEdit(date.today())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("MMM d, yyyy")
        self.date.dateChanged.connect(self.refresh)
        toolbar.addWidget(self.date)
        toolbar.addStretch()
        export = QPushButton("Export sessions CSV")
        export.setEnabled(log is not None)
        export.clicked.connect(self.export)
        toolbar.addWidget(export)
        layout.addLayout(toolbar)
        panels = QHBoxLayout()
        self.panels = []
        rows = ("Sessions", "Study time", "Focus percentage", "Average focus period", "Longest focus period",
                "Distractions per hour", "Time lost to distractions", "Phone detections", "Phone detections per hour")
        for title in ("Daily", "Weekly"):
            frame, panel = card()
            heading = label(title, "title")
            panel.addWidget(heading)
            values = []
            for name in rows:
                row = QHBoxLayout()
                row.addWidget(label(name, "tone", "muted"))
                row.addStretch()
                value = label("—")
                row.addWidget(value)
                values.append(value)
                panel.addLayout(row)
            self.panels.append((heading, values))
            panels.addWidget(frame, 1)
        layout.addLayout(panels)
        self.note = label("Weekly summaries run Monday through Sunday. Sessions are grouped by their start date.", "tone", "muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch()
        self.refresh()

    def refresh(self) -> None:
        if self.log is None:
            self.note.setText("Session storage is unavailable.")
            return
        selected = self.date.date().toPython()
        monday, sunday = week_bounds(selected)
        for (heading, labels), (title, start, end) in zip(
            self.panels, (("Daily", selected, selected), ("Weekly", monday, sunday))
        ):
            heading.setText(title)
            heading.setToolTip(f"{start.isoformat()} – {end.isoformat()}")
            try:
                sessions, totals = self.log.summary(start, end)
            except sqlite3.Error as error:
                self.note.setText(f"Could not read session history. {error}")
                return
            hours = totals.study / 3600
            average = totals.focused / totals.focus_periods if totals.focus_periods else 0
            values = (
                str(sessions), duration(totals.study), percent(totals), duration(average),
                duration(totals.longest_focus), f"{totals.distractions / hours:.1f}" if hours else "—",
                duration(totals.distracted), str(totals.phones), f"{totals.phones / hours:.1f}" if hours else "—",
            )
            for widget, value in zip(labels, values):
                widget.setText(value)

    def export(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Export session statistics", "lock-in-sessions.csv", "CSV (*.csv)")
        if filename:
            try:
                self.log.export(Path(filename))
                self.note.setText(f"Exported sessions to {filename}.")
            except (OSError, sqlite3.Error) as error:
                QMessageBox.warning(self, "Export failed", str(error))


class CalibrationDialog(QDialog):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("LOCK IN calibration")
        self.setMinimumWidth(460)
        self.setModal(True)
        self.index = 0
        self.points: dict[str, Gaze] = {}
        self.samples: list[Gaze] = []
        self.started: float | None = None
        self.last_stamp = -1.0
        self.quality = Quality.POSE
        self.camera_ready = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        self.steps = label("", "tone", "muted")
        layout.addWidget(self.steps)
        self.title = label("", "title")
        layout.addWidget(self.title)
        self.prompt = label("")
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.status = label("Starting camera…", "tone", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        retry = QPushButton("Restart calibration")
        retry.clicked.connect(self.reset)
        self.capture = QPushButton("Capture gaze")
        self.capture.setProperty("primary", True)
        self.capture.setEnabled(False)
        self.capture.clicked.connect(self.begin_sample)
        row.addWidget(cancel)
        row.addWidget(retry)
        row.addStretch()
        row.addWidget(self.capture)
        layout.addLayout(row)
        self.refresh_prompt()

    def refresh_prompt(self) -> None:
        _, title, prompt = CALIBRATION_STEPS[self.index]
        self.steps.setText(f"Step {self.index + 1} of {len(CALIBRATION_STEPS)}")
        self.title.setText(title)
        self.prompt.setText(prompt + " Sit as you normally study and keep the target in view until capture ends.")
        self.progress.setValue(round(100 * self.index / len(CALIBRATION_STEPS)))

    def reset(self) -> None:
        self.index = 0
        self.points.clear()
        self.started = None
        self.refresh_prompt()
        self.capture.setEnabled(self.camera_ready)
        self.status.setText("Ready when you are." if self.camera_ready else "Starting camera…")

    def begin_sample(self) -> None:
        self.started = monotonic()
        self.samples.clear()
        self.capture.setEnabled(False)
        self.status.setText("Look at the target now.")

    def observe(self, sample: Sample, now: float) -> None:
        if not self.camera_ready:
            self.camera_ready = True
            self.capture.setEnabled(True)
            self.status.setText("Ready when you are.")
        if sample.stamp > self.last_stamp:
            self.last_stamp = sample.stamp
            self.quality = sample.measurement.quality
            if self.started is not None and self.started + 1.6 <= sample.stamp <= self.started + 3.6:
                if sample.measurement.gaze is not None:
                    self.samples.append(sample.measurement.gaze)
        if self.started is None:
            return
        elapsed = now - self.started
        if elapsed < 1.6:
            self.status.setText(f"Hold your gaze. Capturing in {max(1, int(2.6 - elapsed))}…")
        elif elapsed < 3.75:
            self.status.setText("Capturing… " + self.quality.value)
        else:
            self.finish_sample()

    def finish_sample(self) -> None:
        self.started = None
        self.capture.setEnabled(True)
        if len(self.samples) < 6:
            self.status.setText(f"Too few valid samples. {self.quality.value}. Adjust your lighting or posture and retry.")
            return
        key = CALIBRATION_STEPS[self.index][0]
        try:
            gaze = robust_sample(self.samples)
            if key not in PRODUCTIVE and min(distance(gaze, self.points[item]) for item in PRODUCTIVE) < 0.72:
                raise ValueError("This reading overlaps your study area. Look further past the screen and retry.")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.points[key] = gaze
        self.index += 1
        if self.index == len(CALIBRATION_STEPS):
            self.accept()
        else:
            self.refresh_prompt()
            self.status.setText("Captured. Move to the next target when ready.")
