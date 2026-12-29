"""Builds the files a phone needs to name sea life in a photo, offline.

Two files and a list of them, all under life/ in the bucket:

  life.json                   what is there now: address, size and SHA-256
                              of each file
  model-<version>.onnx.gz     the photo half of BioCLIP 2, squeezed to 4 bits.
                              Give it a photo, get 768 numbers. One file for
                              every place and every kind
  kinds-<version>.json.gz     each kind in kinds.csv: its names, subject,
                              warning, whether it can kill, its group, the
                              seas it lives in and its own 768 numbers. The
                              nearest kinds to the photo's numbers are the
                              answer. Also the groups in groups.csv, for when
                              a photo doesn't show which kind it is

The kinds' numbers come from the text half of the model, which stays here:
it is as big again, and a phone never needs it.

The kinds outside Europe are those most often photographed in each sea, and
some that are dangerous or well known. A kind lives in a sea when GBIF.org has
an open photo of it there, or two open records of any sort. Its seas are blank
where that isn't known. Nothing here says that a kind is harmless: a blank
warning means only that none is known.

Usage (from the repository root):
  python3 photo_model/build.py --out DIR [--weights DIR] [--keep life.json]

--keep names the life.json that is published now: its recogniser stays and
only the kinds are made again. Without it the recogniser is built too, and
comes out a few bytes different each time, so it gets a new version. Phones
fetch new kinds by themselves only while the recogniser's version is theirs.

BioCLIP 2: (c) its authors, MIT licence,
https://huggingface.co/imageomics/bioclip-2. This is a changed copy: half
of the model, rounded to 4 bits.
"""

import argparse
import base64
import csv
import gzip
import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = os.path.join(HERE, "kinds.csv")
GROUPS = os.path.join(HERE, "groups.csv")
LANGUAGES = ["en", "fr", "de", "es"]
FORMAT = 1
SIZE = 224          # the photo is squashed to SIZE x SIZE
NUMBERS = 768
MEAN = [0.48145466, 0.4578275, 0.40821073]
STD = [0.26862954, 0.26130258, 0.27577711]
REPO = "imageomics/bioclip-2"
WEIGHTS = "open_clip_model.safetensors"
WEIGHTS_BYTES = 1710517724
CONFIG = "open_clip_config.json"
CREDIT = ("Photo recognition: BioCLIP 2 (MIT licence), changed: reduced to "
          "its photo half and rounded to 4 bits. Where kinds live and most "
          "of their names: GBIF.org (CC0 and CC BY records), summarised. "
          "Neither endorses this product.")

SUBJECTS = ["fish", "anemone", "jelly", "shell", "star", "weed", "whale",
            "bird"]
WARNINGS = ["", "spines", "venomous_spines", "stings", "stings_badly",
            "bites", "nips", "poisonous", "electric_shock"]
SEAS = """adriatic alaska andaman arabia arctic argentina atlanticCanada baltic
biscay blackSea brazil california caribbean channel eastAfrica eastAustralia
eastBaltic eastMed gulfOfMexico hawaii iberia iceland india irishSea islands
japan newZealand northOcean northSea norway pacificCentralAmerica
pacificNorthWest peruChile redSea scotland southAfrica southAustralia
southChina southEastAfrica southEastAsia southOcean southPacific
tropicalAustralia usNorthEast usSouthEast warmOcean westAfrica
westMed""".split()


def read_kinds(path=KINDS):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def prompt(kind):
    """What the text half is asked for: a wording it was trained on."""
    return f"a photo of {kind['name']} with common name {kind['common']}."


def pack_groups(groups):
    return [{"name": g["name"], "words": {x: g[x] for x in LANGUAGES},
             "subject": g["subject"], "warning": g["warning"],
             "deadly": g["deadly"] == "1"} for g in groups]


def pack_kinds(kinds, vectors, groups=()):
    """The kinds file's contents. Anything new is added beside what was there
    and FORMAT stays: phones with an older app still read this file. Each vector (length 1) is rounded to
    whole numbers from -127 to 127, a byte each, and carries its scale."""
    out = []
    for kind, v in zip(kinds, vectors, strict=True):
        top = max(abs(float(x)) for x in v) or 1.0
        whole = bytes(round(float(x) / top * 127) & 0xFF for x in v)
        out.append({"name": kind["name"], "common": kind["common"],
                    "subject": kind["subject"], "warning": kind["warning"],
                    "deadly": kind["deadly"] == "1",
                    "group": kind["group"], "areas": kind["seas"].split(),
                    "scale": round(top / 127, 9),
                    "numbers": base64.b64encode(whole).decode()})
    return {"format": FORMAT, "groups": pack_groups(groups), "kinds": out}


def write_gz(folder, stem, ending, data):
    """Writes DATA zipped, named after its contents, and returns its entry
    in life.json. The same data always makes the same file."""
    version = hashlib.sha256(data).hexdigest()[:12]
    name = f"{stem}-{version}{ending}.gz"
    zipped = gzip.compress(data, 9, mtime=0)
    with open(os.path.join(folder, name), "wb") as f:
        f.write(zipped)
    return {"url": f"life/{name}", "version": version, "size": len(zipped),
            "sha256": hashlib.sha256(zipped).hexdigest(),
            "unpacked": len(data)}


def fetch_weights(folder):
    import urllib.request
    os.makedirs(folder, exist_ok=True)
    for name in (CONFIG, WEIGHTS):
        path = os.path.join(folder, name)
        if not os.path.exists(path):
            urllib.request.urlretrieve(
                f"https://huggingface.co/{REPO}/resolve/main/{name}", path)
    size = os.path.getsize(os.path.join(folder, WEIGHTS))
    if size != WEIGHTS_BYTES:
        raise SystemExit(f"::error::the weights are {size} bytes, not the "
                         f"{WEIGHTS_BYTES} this was tested with")


def load(folder):
    from open_clip.model import CLIP
    from safetensors.torch import load_file
    with open(os.path.join(folder, CONFIG)) as f:
        cfg = json.load(f)["model_cfg"]
    text = {k: v for k, v in cfg["text_cfg"].items()
            if k != "hf_tokenizer_name"}
    model = CLIP(embed_dim=cfg["embed_dim"], vision_cfg=cfg["vision_cfg"],
                 text_cfg=text, quick_gelu=cfg.get("quick_gelu", False))
    model.load_state_dict(load_file(os.path.join(folder, WEIGHTS)))
    return model.eval()


def name_numbers(model, kinds):
    import open_clip
    import torch
    tok, out = open_clip.SimpleTokenizer(), []
    with torch.no_grad():
        for i in range(0, len(kinds), 64):
            v = model.encode_text(tok([prompt(k) for k in kinds[i:i + 64]]))
            out.append(torch.nn.functional.normalize(v, dim=1))
    return torch.cat(out).numpy()


def photo_half(model):
    """The photo half, its attention rewritten as plain layers: the
    squeezer only knows those, and would leave half the model full size."""
    import torch

    class Attention(torch.nn.Module):
        def __init__(self, old):
            super().__init__()
            self.heads = old.num_heads
            width = old.in_proj_weight.shape[1]
            parts = []
            for w, b in zip(old.in_proj_weight.chunk(3),
                            old.in_proj_bias.chunk(3)):
                part = torch.nn.Linear(width, width)
                part.weight = torch.nn.Parameter(w.clone())
                part.bias = torch.nn.Parameter(b.clone())
                parts.append(part)
            self.q, self.k, self.v = parts
            self.out = old.out_proj

        def forward(self, x, *_, **__):
            n, count, width = x.shape
            each = width // self.heads

            def split(t):
                return t.reshape(n, count, self.heads, each).transpose(1, 2)
            q, k, v = split(self.q(x)), split(self.k(x)), split(self.v(x))
            weight = ((q @ k.transpose(-1, -2)) * each ** -0.5).softmax(-1)
            return self.out((weight @ v).transpose(1, 2)
                            .reshape(n, count, width))

    class Photo(torch.nn.Module):
        def __init__(self, visual):
            super().__init__()
            self.visual = visual

        def forward(self, x):
            return torch.nn.functional.normalize(self.visual(x), dim=-1)

    photo = Photo(model.visual).eval()
    x = torch.randn(1, 3, SIZE, SIZE)
    with torch.no_grad():
        before = photo(x)
        for block in model.visual.transformer.resblocks:
            block.attn = Attention(block.attn)
        off = float((photo(x) - before).abs().max())
    if off > 1e-4:
        raise SystemExit(f"::error::the rewritten model differs by {off}")
    return photo


def squeeze(photo, folder):
    """The photo half as an ONNX file's bytes, at 4 bits."""
    import onnx
    import torch
    from onnxruntime.quantization.matmul_nbits_quantizer import (
        MatMulNBitsQuantizer)
    path = os.path.join(folder, "photo.onnx")
    torch.onnx.export(photo, (torch.randn(1, 3, SIZE, SIZE),), path,
                      input_names=["image"], output_names=["numbers"],
                      opset_version=21, dynamo=True, external_data=True)
    q = MatMulNBitsQuantizer(onnx.load(path), bits=4, block_size=32,
                             is_symmetric=False, accuracy_level=4)
    q.process()
    return q.model.model.SerializeToString(deterministic=True)


def check(data, photo):
    """The squeezed file runs, and says nearly what the full one does."""
    import numpy as np
    import onnxruntime
    import torch
    session = onnxruntime.InferenceSession(
        data, providers=["CPUExecutionProvider"])
    torch.manual_seed(1)
    x = torch.randn(1, 3, SIZE, SIZE)
    small = session.run(None, {"image": x.numpy()})[0][0]
    with torch.no_grad():
        full = photo(x).numpy()[0]
    same = float(np.dot(small, full))
    print(f"squeezed and full agree: {same:.4f} (1 is the same)")
    if small.shape != (NUMBERS,) or same < 0.95:
        raise SystemExit("::error::the squeezed model is not good enough")


def kept_model(path):
    """The recogniser in the published list at PATH, or None if there is no
    such file. One made for other photo settings can't be kept."""
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        live = json.load(f)
    if (live["format"], live["size"], live["mean"], live["std"]) != (
            FORMAT, SIZE, MEAN, STD):
        raise SystemExit("::error::the published recogniser is of another "
                         "kind: build a new one")
    return {k: live["model"][k] for k in ("url", "version", "size", "sha256",
                                          "unpacked")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--weights", default="weights")
    ap.add_argument("--keep", help="the published life.json")
    a = ap.parse_args()
    recogniser = kept_model(a.keep)
    fetch_weights(a.weights)
    folder, work = os.path.join(a.out, "life"), os.path.join(a.out, "work")
    os.makedirs(folder, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    kinds, model = read_kinds(), load(a.weights)
    packed = pack_kinds(kinds, name_numbers(model, kinds),
                        read_kinds(GROUPS))
    if recogniser is None:
        photo = photo_half(model)
        data = squeeze(photo, work)
        check(data, photo)
        recogniser = write_gz(folder, "model", ".onnx", data)
    else:
        print(f"keeping the published recogniser {recogniser['version']}")
    index = {
        "format": FORMAT, "size": SIZE, "mean": MEAN, "std": STD,
        "credit": CREDIT,
        "model": recogniser,
        "kinds": write_gz(folder, "kinds", ".json", json.dumps(
            packed, ensure_ascii=False, separators=(",", ":")).encode()),
    }
    with open(os.path.join(folder, "life.json"), "w") as f:
        json.dump(index, f, indent=1)
    print(json.dumps(index, indent=1))


if __name__ == "__main__":
    main()
