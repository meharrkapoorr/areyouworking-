# LOCK IN

LOCK IN is a local macOS study monitor. It learns the gaze directions you use for your screen, keyboard and notebook. It warns you when you look away for too long or a visible phone stays in the camera frame. Camera processing, alerts and analytics run on your Mac.

## Install on macOS

1. Install **Python 3.11** on your Mac. LOCK IN supports Apple Silicon and Intel Macs running macOS 13 or later. [Python for macOS](https://www.python.org/downloads/macos/)
2. Open Terminal and run these commands in order.

   ```sh
   git clone https://github.com/meharrkapoorr/areyouworking-.git
   cd areyouworking-
   ./install-macos.sh
   ./lock-in
   ```

3. Click **Start monitoring**, allow camera access when prompted, and follow the calibration prompts.

To launch again, open Terminal in the cloned folder and run `./lock-in`. The first install uses the internet for Python packages and checks the phone model included in this repository. Monitoring works offline.

On Apple Silicon, use a native Terminal session to install the arm64 packages. For a Python executable outside your PATH, run `LOCKIN_PYTHON=/path/to/python3.11 ./install-macos.sh`.

## Start studying

1. Click **Start monitoring**. On your first session, LOCK IN opens calibration. Use your normal seating position, screen angle, glasses and lighting.
2. For each of the ten prompts, click **Capture gaze**, move your gaze to the requested spot and hold it until capture finishes. The steps cover the screen centre and all four corners, keyboard, notebook, left, right and a distant point above the laptop. Leave your notebook where you usually study. Move your head as you naturally would.
3. Use **Take a break** when you step away deliberately. The camera and alerts pause and the current session stays open. Click **Resume** to continue or **Stop** to finish. **Calibrate** is available during a session and temporarily pauses monitoring.

The default gaze alert starts after **more than 15 seconds** of clear off-workspace gaze. Phone detection runs separately and takes priority, including when you're looking down. An alert starts when positive phone evidence spans at least **2 seconds**. A single missed phone inference can be bridged briefly. A phone remains a distraction anywhere it is visible in the frame, so keep it outside the camera view while studying.

The siren and popup clear after **3 continuous seconds** in your study area with fresh phone inference and no suspected phone. **Command–Shift–9** silences the current siren. The dashboard reports when the shortcut is available only while LOCK IN is active. You can also use **Esc** on the popup or click **Silence alarm**. Muting leaves the popup visible until recovery, a break or session stop. Use **Settings → Test siren** at a low volume to check the sound on your speakers or headphones. The app adjusts its own sound level and uses a generated, peak-limited WAV.

## Permissions and background use

- **Camera.** Allow access when macOS prompts on the first calibration or monitoring attempt. If you previously declined, go to **System Settings → Privacy & Security → Camera** and enable the launcher listed there, usually Terminal or your terminal app. Quit and reopen that launcher, then run `./lock-in` again. Close another camera app if it is holding the webcam.
- **Notifications.** The popup and siren work independently of system notifications. To use notification banners, enable **Show system notifications** in Settings and allow the listed sender under **System Settings → Notifications**. macOS may list the Python launcher as the sender. Focus modes can suppress notification banners.
- **Menu bar.** Enable **Show the menu bar icon** in Settings for start, stop, break and silence controls. Close the window to hide it while the icon is visible. Use **Quit LOCK IN** on the icon's menu to quit. Enabling system notifications also displays the icon.
- **Foreground.** LOCK IN requests application activation and centres a non-modal floating popup on the display under the pointer. macOS determines whether it appears over another Space or a full-screen application. The siren and emergency shortcut are independent of the popup's visibility.

## Settings

Save changes while stopped or on break. The project ships with `config.toml` defaults. Saving in the UI writes overrides to your local settings file.

| Setting | Default |
| --- | --- |
| Gaze distraction delay | 15 seconds |
| Phone confirmation time | 2 seconds |
| Recovery time | 3 seconds |
| Siren volume | 35% of the application level |
| Camera processing rate | 15 frames per second |
| Phone confidence | 60% |
| Away alerts | Off |
| Webcam preview | Off |
| Popup and audio alerts | On |
| Menu bar and system notifications | Off |
| Break mode | Activated manually |

## Analytics and privacy

The Monitor tab shows study time, focused and distracted time, alert episodes, confirmed phone episodes and focus percentage. Focus percentage is focused time divided by study time. Study time excludes breaks and calibration, and includes time labelled Away or Tracking uncertain. Those labels are recorded separately from distracted time unless away alerts are enabled. Short, confident look-aways contribute to distracted time even when they end before the alert threshold.

The Analytics tab shows daily and Monday–Sunday weekly summaries for a selected date, including average and longest uninterrupted focus, alerts per study hour, time lost and confirmed phone detections per study hour. A gap in confident tracking ends a focus period when it exceeds the blink grace interval. Phone counts represent confirmed appearances in view. Sessions are grouped by local start date, including sessions that cross midnight. Use **Export sessions CSV** to export individual session statistics.

LOCK IN saves data under `~/Library/Application Support/LOCK IN/`.

| File | Contents |
| --- | --- |
| `settings.toml` | Your settings overrides |
| `calibration.json` | Median head and iris measurements for the ten calibration targets |
| `sessions.sqlite3` | Session timestamps and aggregate timing and count metrics |

The camera pipeline holds recent frames in memory and discards them as processing advances. The optional preview is live. SQLite writes a checkpoint about every 12 seconds and again at stop, and CSV export uses aggregate rows. An interrupted session can retain its last checkpoint. The runtime makes no network requests.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| `python3.11` missing or pip cannot verify the download | Install Python 3.11 from python.org. If that installer provided **Install Certificates.command**, run it before retrying. Check internet access to PyPI and GitHub during setup. |
| Camera inaccessible | Check macOS Camera settings for your terminal launcher, relaunch Terminal and close other apps using the camera. |
| Phone model missing | From the folder containing `install-macos.sh`, run `.venv/bin/python -m lockin.assets` to install the model on its own. You can also place the supplied `yolov5n.onnx` file in that folder's `models/` directory and click **Start monitoring** again. |
| `No module named 'lockin.alerts'` | Follow the setup steps from a fresh clone. The repository includes the complete alert module with the macOS popup fix. |
| Calibration rejects a sample | Hold still for the full countdown and capture. Put a soft light in front of you and reduce reflections from glasses. For left, right and above, pick targets clearly separated from the productive area. |
| Status remains **Tracking uncertain** | Adjust lighting, sit where both eyes are visible, and recalibrate after changing seat, screen angle, glasses or notebook position. |
| Keyboard or notebook is marked distracted | Recalibrate with the items in their normal positions. Keep the keyboard and notebook well within the camera's view of your face, with both eyes visible when looking down. |
| Phone is missed or detected intermittently | Bring more of the phone into the camera frame and improve the light. Turn it so a recognizable face or back is visible. Adjust phone confidence or increase the confirmation time if objects are frequently mistaken for a phone. |
| Popup appears behind a full-screen app | Use windowed mode for that app if showing the floating popup is important to you. Check the siren and emergency shortcut while the other app is active. |
| Shortcut is unavailable system-wide | Check whether another app uses Command–Shift–9 or whether a second LOCK IN instance is running. Use the dashboard or popup silence button in the meantime. |
| Slow tracking or a busy fan | Disable preview and lower the camera processing rate. Inference skips obsolete frames. The model runs about three times per second on hardware that can keep up and automatically runs less frequently when inference takes longer. |
| You need to reset a calibration or an invalid setting | Recalibrate in the app, or quit and move `calibration.json` or `settings.toml` out of the data folder so LOCK IN can recreate it. |

An ordinary webcam can estimate gaze direction and head pose. A look into the distance along the same line as the laptop screen can appear identical to a look at the screen. Hidden phones and extreme angles may be missed. Lighting, reflections, the camera angle and how much of your face or phone is visible all affect accuracy.

## Architecture and verification

- `vision.py` measures both irises with MediaPipe Face Mesh and estimates head pose with OpenCV. It runs the Ultralytics YOLOv5n v7.0 COCO model with OpenCV DNN. See the upstream [release and model files](https://github.com/ultralytics/yolov5/releases/tag/v7.0).
- `pipeline.py` runs capture, landmarks and object inference in separate workers with bounded buffers and stale-data handling.
- `gaze.py` and `attention.py` handle calibration, gaze smoothing, confidence, debounce, timers and live totals.
- `app.py`, `views.py` and `alerts.py` implement the Qt desktop, generated audio, popup, native shortcut and menu bar.
- `storage.py` handles SQLite history, summaries and CSV export.

Run the automated tests after installing.

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m lockin.verify
```

The dependency resolver found binary distributions for Python 3.11 on both macOS architectures with deployment target 13.0. The Linux build environment exercised both models, tested alerts and timers with controlled inputs, ran the Qt interface offscreen through calibration and a study session, and verified SQLite and CSV output.

Use a physical Mac to verify first-run camera permission, real-time tracking with your glasses and lighting, phone detection at the angles you hold it, CPU and battery load over a long session, actual siren playback, native notification delivery, menu bar behavior and the global shortcut and popup while another app is active.
