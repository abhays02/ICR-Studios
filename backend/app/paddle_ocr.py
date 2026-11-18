"""Offline PP-OCRv6 Tiny recognizer for Studio's existing field crops."""
import io
from math import ceil
from pathlib import Path

import yaml


MODEL_ID = "PaddlePaddle/PP-OCRv6_tiny_rec_onnx"
REVISION = "2612ab37152ae0a677521bae4e1e3d4fb4cf7c30"
FILES = {
    "inference.onnx": "9ef676d6ed3c88256a2d92c640c44f25b0c40947e111b14b8be8f594091563e6",
    "inference.yml": "66170210bad538e83fff3c4a3867e547d6bf20b50d64b20347c4b913f3034ea1",
}


def status(directory):
    present = all((Path(directory) / name).is_file() for name in FILES)
    return {"model_id": MODEL_ID, "revision": REVISION, "inference_tested": False,
            "status": "artifact_present_not_loaded" if present else "model_unavailable",
            "checksum_verification": "required_on_load"}


class PaddleOCR:
    def __init__(self, directory, device):
        self.directory = Path(directory)
        self.device = device
        self.session = None

    def load(self):
        from .ocr import ModelError, digest_file

        if status(self.directory)["status"] == "model_unavailable":
            raise ModelError("model_unavailable")
        if self.device not in ("cpu", "auto"):
            raise ModelError("device_unavailable")
        try:
            import onnxruntime as ort
        except ImportError:
            raise ModelError("dependency_unavailable") from None
        try:
            for name, expected in FILES.items():
                if digest_file(self.directory / name) != expected:
                    raise ValueError("Model checksum mismatch")
            config = yaml.safe_load((self.directory / "inference.yml").read_text(encoding="utf-8"))
            self.characters = [""] + config["PostProcess"]["character_dict"] + [" "]
            self.height, self.width = config["PreProcess"]["transform_ops"][2]["RecResizeImg"]["image_shape"][1:]
            ort.disable_telemetry_events()
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            self.session = ort.InferenceSession(str(self.directory / "inference.onnx"),
                                                sess_options=options, providers=["CPUExecutionProvider"])
        except Exception:
            raise ModelError("artifact_invalid") from None

    def infer(self, raw, max_tokens):
        from .ocr import ModelError

        if self.session is None:
            self.load()
        import numpy as np
        from PIL import Image

        model_input = self.session.get_inputs()[0]
        with Image.open(io.BytesIO(raw)) as image:
            requested_width = ceil(self.height * image.width / image.height)
            fixed_width = model_input.shape[-1]
            width = fixed_width if isinstance(fixed_width, int) else min(3200, max(self.width, requested_width))
            resized_width = min(width, requested_width)
            resized = image.convert("RGB").resize((resized_width, self.height), Image.Resampling.BILINEAR)
            bgr = np.asarray(resized, dtype=np.float32)[:, :, ::-1]
        pixels = np.zeros((1, 3, self.height, width), dtype=np.float32)
        pixels[0, :, :, :resized_width] = bgr.transpose(2, 0, 1) / 127.5 - 1
        scores = self.session.run(None, {model_input.name: pixels})[0]
        if scores.ndim != 3 or scores.shape[-1] != len(self.characters):
            raise ModelError("artifact_invalid")
        indices = scores[0].argmax(axis=-1)
        text = "".join(self.characters[index] for step, index in enumerate(indices)
                       if index and (step == 0 or index != indices[step - 1]))
        return {"raw_text": text[:max_tokens], "confidence": None, "confidence_kind": "unavailable",
                "device": "cpu", "dtype": "float32", "model_used": MODEL_ID,
                "truncated": len(text) > max_tokens}

    def unload(self):
        self.session = None
