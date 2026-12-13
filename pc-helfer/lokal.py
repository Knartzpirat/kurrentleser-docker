"""Lokaler Leser auf der GPU: Kraken findet Zeilen, TrOCR Kurrent liest sie. Wird von helfer.py benutzt."""
import torch
from PIL import Image
from kraken import blla
from kraken.containers import BaselineLine
from kraken.lib.segmentation import extract_polygons
from transformers import TrOCRProcessor, VisionEncoderDecoderModel

MODELLE = {"19": "dh-unibe/trocr-kurrent", "XVI": "dh-unibe/trocr-kurrent-XVI-XVII"}
_geladen = {}


def lade(welches):
    if welches not in _geladen:
        name = MODELLE[welches]
        _geladen[welches] = (TrOCRProcessor.from_pretrained(name),
                             VisionEncoderDecoderModel.from_pretrained(name, use_safetensors=True).to("cuda").eval())
    return _geladen[welches]


def zeilen(bild):
    seg = blla.segment(bild, device="cuda")
    for ausschnitt, zeile in extract_polygons(bild, seg):
        # schmale Schnipsel (Spaltenzahlen, Striche) kann das Zeilenmodell nicht lesen
        if ausschnitt.width > 3 * ausschnitt.height:
            yield ausschnitt.convert("RGB")


def lies(bild, welches="19"):
    proc, modell = lade(welches)
    stuecke, text = list(zeilen(bild)), []
    for i in range(0, len(stuecke), 8):
        px = proc(images=stuecke[i:i + 8], return_tensors="pt").pixel_values.to("cuda")
        with torch.inference_mode():
            ids = modell.generate(px, max_new_tokens=128)
        text += proc.batch_decode(ids, skip_special_tokens=True)
    return text


def vram():
    """Spitze des GPU-Speichers dieses Prozesses in MB."""
    return int(torch.cuda.max_memory_allocated() / 2**20)


