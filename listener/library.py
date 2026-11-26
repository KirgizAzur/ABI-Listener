"""Catalog, reference sounds, template cache and public JSON views."""
from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import config as C
from . import dsp

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Template:
    sound_id: int
    direction: str  # "up" | "down"
    name: str       # reference file base name
    scale: int      # patch length in frames
    vec: np.ndarray  # L2-normalised flatten patch
    start: int      # start frame inside the reference


def _norm_ref(name: str) -> str:
    return name.lower().replace("-", "_")


def _strip_direction(base: str) -> str:
    return re.sub(r"_(?:up|down)(?:_\d+)?$", "", base, flags=re.IGNORECASE)


def _direction_of(base: str) -> str | None:
    m = re.search(r"_(up|down)(?:_\d+)?$", base, flags=re.IGNORECASE)
    return m.group(1).lower() if m else None


def _choose_starts(lm: np.ndarray, scale: int) -> list[int]:
    """Frame offsets for template anchors (peak cluster + active region)."""
    n = lm.shape[0]
    if n < scale:
        return []
    e = lm.mean(axis=1)
    active = np.where(e > e.max() - 12.0)[0]
    if active.size == 0:
        return [0]
    a, b = int(active[0]), int(active[-1])
    p = int(np.argmax(e))
    cand = {
        p - scale // 2,
        p - scale // 2 - 4,
        p - scale // 2 + 4,
        a - 2,
        a + 2,
        a + 6,
        b - scale,
        b - scale - 4,
        max(0, (a + b) // 2 - scale // 2),
    }
    # Uniform coverage of the active region: real captures can start/end
    # anywhere, not just at the peak.
    span = max(1, (b - a) // 8)
    for s in range(a, max(a + 1, b - scale + 1), span):
        cand.add(s)
    out = sorted({int(np.clip(s, 0, n - scale)) for s in cand})
    dedup: list[int] = []
    for s in out:
        if not dedup or s - dedup[-1] >= 3:
            dedup.append(s)
    return dedup


def _fingerprint(ref_paths: list[str]) -> str:
    h = hashlib.sha256()
    h.update(f"v{C.TEMPLATE_CACHE_VERSION}|{C.SR}|{C.N_FFT}|{C.HOP}|{C.N_MELS}|{C.SCALES}".encode())
    for path in sorted(ref_paths):
        st = os.stat(path)
        h.update(f"{os.path.basename(path)}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()


class ReferenceLibrary:
    """Loads catalog.json + reference/*.ogg and builds the template bank."""

    def __init__(self, base_dir: str | None = None) -> None:
        self.base_dir = base_dir or C.BASE_DIR
        self.reference_dir = os.path.join(self.base_dir, "reference")
        self.catalog_path = os.path.join(self.base_dir, "catalog.json")
        self.cache_dir = os.path.join(self.base_dir, C.CACHE_DIR_NAME)
        os.makedirs(self.cache_dir, exist_ok=True)

        with open(self.catalog_path, "r", encoding="utf-8") as fh:
            self.catalog: dict[str, Any] = json.load(fh)

        self.sounds: list[dict[str, Any]] = []
        self.sounds_by_id: dict[int, dict[str, Any]] = {}
        self.ref_to_sound: dict[str, int] = {}
        self.ref_to_direction: dict[str, str] = {}
        self.templates: list[Template] = []
        self.ref_names: list[str] = []
        self.build_seconds = 0.0
        self.cache_hit = False

        self._build_catalog_view()
        self._load_templates()
        # Upper bound of each reference's active region, used to reject
        # implausibly long "sounds" (a sustained tone or music note).
        self.ref_end_frames: dict[str, int] = {}
        for t in self.templates:
            self.ref_end_frames[t.name] = max(self.ref_end_frames.get(t.name, 0), t.start + t.scale)

    # ------------------------------------------------------------------ setup
    def _build_catalog_view(self) -> None:
        items_by_sound: dict[int, list[dict[str, Any]]] = {}
        for raw in self.catalog.get("items", []):
            sid = int(raw.get("soundId") or 0)
            if not sid:
                continue
            size = raw.get("size") or [1, 1]
            try:
                w, h = int(size[0]), int(size[1])
            except Exception:
                w, h = 1, 1
            item = {
                "id": int(raw.get("id") or 0),
                "name": raw.get("name") or raw.get("nameZh") or str(raw.get("id")),
                "nameZh": raw.get("nameZh") or "",
                "soundId": sid,
                "size": [w, h],
                "rarity": int(raw.get("rarity") or 1),
                "rarityName": C.RARITY_NAMES.get(int(raw.get("rarity") or 1), "Обычный"),
                "price": int(raw.get("contactPrice") or 0),
                "category": raw.get("category") or "",
                "icon": f"/static/icons/{int(raw.get('id') or 0)}.png",
            }
            items_by_sound.setdefault(sid, []).append(item)

        for raw in sorted(self.catalog.get("sounds", []), key=lambda s: int(s.get("id") or 0)):
            sid = int(raw.get("id") or 0)
            pickup = raw.get("pickup") or ""
            drop = raw.get("drop") or ""
            base = pickup or drop
            prefix = _strip_direction(base)
            label = C.SOUND_LABELS.get(prefix)
            if not label:
                label = prefix.replace("_", " ").strip() or f"Звук {sid}"
            items = items_by_sound.get(sid, [])
            items.sort(key=lambda it: (-it["rarity"], -it["price"], it["name"].lower()))
            sound = {
                "id": sid,
                "pickup": pickup,
                "drop": drop,
                "label": label,
                "items": items,
                "itemCount": len(items),
                "pickupLabel": "Поднят" if pickup else "",
                "dropLabel": "Положить" if drop else "",
            }
            self.sounds.append(sound)
            self.sounds_by_id[sid] = sound
            if pickup:
                self.ref_to_sound[pickup] = sid
                self.ref_to_direction[pickup] = "up"
            if drop:
                self.ref_to_sound[drop] = sid
                self.ref_to_direction[drop] = "down"

    def _load_templates(self) -> None:
        ref_paths = sorted(glob.glob(os.path.join(self.reference_dir, "*.ogg")))
        ref_paths += sorted(glob.glob(os.path.join(self.reference_dir, "*.wav")))
        self.ref_names = [os.path.splitext(os.path.basename(p))[0] for p in ref_paths]
        fp = _fingerprint(ref_paths) if ref_paths else "empty"
        cache_path = os.path.join(self.cache_dir, C.CACHE_FILE)
        t0 = time.time()

        if ref_paths and os.path.exists(cache_path):
            try:
                with np.load(cache_path, allow_pickle=False) as z:
                    if str(z["fingerprint"]) == fp:
                        self._templates_from_npz(z)
                        self.cache_hit = True
                        self.build_seconds = time.time() - t0
                        log.info("Templates loaded from cache: %d in %.3fs", len(self.templates), self.build_seconds)
                        return
            except Exception as exc:
                log.warning("Template cache is unusable (%s); rebuilding", exc)

        self._build_templates(ref_paths)
        self.build_seconds = time.time() - t0
        try:
            self._save_cache(cache_path, fp)
        except Exception as exc:
            log.warning("Could not save template cache: %s", exc)

    def _build_templates(self, ref_paths: list[str]) -> None:
        templates: list[Template] = []
        for path in ref_paths:
            base = os.path.splitext(os.path.basename(path))[0]
            sid = self.ref_to_sound.get(base)
            direction = self.ref_to_direction.get(base)
            if sid is None or direction is None:
                continue
            try:
                import soundfile as sf

                data, sr = sf.read(path, dtype="float32", always_2d=True)
            except Exception as exc:
                log.warning("Cannot read reference %s: %s", base, exc)
                continue
            x = dsp.prepare(data, sr, for_template=True)
            if float(np.max(np.abs(x))) < 1e-5:
                continue
            lm = dsp.logmel(x)
            n = lm.shape[0]
            scales = [24]
            if n < 30:
                scales.append(12 if n >= 12 else 8)
            for scale in scales:
                for start in _choose_starts(lm, scale):
                    vec = dsp.normalize_patch(lm[start:start + scale])
                    if float(np.linalg.norm(vec)) < 1e-4:
                        continue
                    templates.append(Template(int(sid), direction, base, scale, vec, int(start)))
        self.templates = templates
        log.info(
            "Built %d templates from %d references",
            len(templates), len(ref_paths),
        )

    def _save_cache(self, path: str, fingerprint: str) -> None:
        if not self.templates:
            return
        max_dim = max(t.vec.size for t in self.templates)
        n = len(self.templates)
        vec = np.zeros((n, max_dim), dtype=np.float32)
        dim = np.zeros(n, dtype=np.int16)
        scales = np.zeros(n, dtype=np.int16)
        sound_ids = np.zeros(n, dtype=np.int32)
        starts = np.zeros(n, dtype=np.int16)
        directions = np.empty(n, dtype="<U4")
        names = np.empty(n, dtype="<U80")
        for i, t in enumerate(self.templates):
            vec[i, :t.vec.size] = t.vec
            dim[i] = t.vec.size
            scales[i] = t.scale
            sound_ids[i] = t.sound_id
            starts[i] = t.start
            directions[i] = t.direction
            names[i] = t.name
        tmp = path + ".tmp.npz"
        np.savez(
            tmp,
            fingerprint=np.array(fingerprint),
            vec=vec, dim=dim, scales=scales, sound_ids=sound_ids,
            starts=starts, directions=directions, names=names,
        )
        os.replace(tmp, path)
        log.info("Template cache saved: %s", path)

    def _templates_from_npz(self, z: Any) -> None:
        vec = z["vec"]
        dim = z["dim"].astype(int)
        scales = z["scales"].astype(int)
        sound_ids = z["sound_ids"].astype(int)
        starts = z["starts"].astype(int)
        directions = z["directions"].astype(str)
        names = z["names"].astype(str)
        out = []
        for i in range(len(dim)):
            out.append(
                Template(
                    sound_id=int(sound_ids[i]),
                    direction=str(directions[i]),
                    name=str(names[i]),
                    scale=int(scales[i]),
                    vec=np.ascontiguousarray(vec[i, :dim[i]], dtype=np.float32),
                    start=int(starts[i]),
                )
            )
        self.templates = out

    # ----------------------------------------------------------------- public
    def item_for(self, sound_id: int) -> dict[str, Any] | None:
        return self.sounds_by_id.get(int(sound_id))

    def sound_public(self, sound_id: int) -> dict[str, Any] | None:
        s = self.sounds_by_id.get(int(sound_id))
        if not s:
            return None
        return {
            "id": s["id"],
            "label": s["label"],
            "pickup": s["pickup"],
            "drop": s["drop"],
            "itemCount": s["itemCount"],
            "items": s["items"],
        }

    def catalog_public(self) -> dict[str, Any]:
        return {
            "source": self.catalog.get("source", ""),
            "dataVersion": self.catalog.get("data_version", ""),
            "sounds": self.sounds,
            "soundCount": len(self.sounds),
            "itemCount": sum(s["itemCount"] for s in self.sounds),
            "templates": len(self.templates),
        }

    def status(self) -> dict[str, Any]:
        return {
            "sounds": len(self.sounds),
            "items": sum(s["itemCount"] for s in self.sounds),
            "templates": len(self.templates),
            "references": len(self.ref_names),
            "cacheHit": self.cache_hit,
            "buildSeconds": round(self.build_seconds, 3),
        }
