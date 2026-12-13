"""Installer-only download and integrity check for the YOLO model."""

import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
import urllib.request

from .config import ROOT

MODEL = ROOT / "models" / "yolov5n.onnx"
URL = "https://github.com/ultralytics/yolov5/releases/download/v7.0/yolov5n.onnx"
SHA256 = "04f0e55c26f58d17145b36045780fe1250d5bd2187543e11568e5141d05b3262"
SIZE = 3981910


def install_model(destination: Path = MODEL) -> None:
    if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == SHA256:
        print("YOLOv5n model is ready.")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(URL, timeout=60) as response:
        payload = response.read(SIZE + 1)
    if len(payload) != SIZE or hashlib.sha256(payload).hexdigest() != SHA256:
        raise RuntimeError("The YOLO model checksum did not match. Run the installer again.")
    with NamedTemporaryFile(dir=destination.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(payload)
            file.close()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    print("Installed verified YOLOv5n model.")


if __name__ == "__main__":
    install_model()
