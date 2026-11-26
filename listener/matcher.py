"""Temporal patch matcher and event extraction."""
from __future__ import annotations

import logging
from typing import Any

import numpy as np

from . import config as C
from . import dsp
from .library import ReferenceLibrary, Template

log = logging.getLogger(__name__)


class Matcher:
    """Matches a waveform against the template bank and returns events.

    The score for a frame is the cosine similarity between the query patch and
    the best template of each sound.  A candidate accumulates while one sound
    stays on top; a candidate is accepted either by a very strong peak or by a
    sustained run with a large lead over the second sound.
    """

    def __init__(self, library: ReferenceLibrary) -> None:
        self.library = library
        self.templates: list[Template] = library.templates
        self.by_scale: dict[int, list[Template]] = {}
        for t in self.templates:
            self.by_scale.setdefault(t.scale, []).append(t)
        self.mats = {
            scale: np.stack([t.vec for t in group]).astype(np.float32)
            for scale, group in self.by_scale.items()
        }
        self.meta = {
            scale: [(t.sound_id, t.direction, t.name) for t in group]
            for scale, group in self.by_scale.items()
        }
        self.sound_ids = sorted({t.sound_id for t in self.templates})
        self._sound_index = {sid: i for i, sid in enumerate(self.sound_ids)}
        self._templates_by_sound: dict[int, list[Template]] = {}
        for t in self.templates:
            self._templates_by_sound.setdefault(t.sound_id, []).append(t)
        # Cache the per-sound templates grouped by scale for direction lookup.
        self._sound_by_scale: dict[tuple[int, int], list[Template]] = {}
        for t in self.templates:
            self._sound_by_scale.setdefault((t.sound_id, t.scale), []).append(t)

    # ------------------------------------------------------------------ core
    def frame_scores(self, lm: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return per-frame top1 score, top2 score and top1 sound id."""
        n = lm.shape[0]
        n_sounds = len(self.sound_ids)
        if n_sounds == 0:
            return np.zeros(n, np.float32), np.zeros(n, np.float32), np.zeros(n, np.int32)
        best = np.full((n, n_sounds), -1.0, dtype=np.float32)
        for scale, group in self.by_scale.items():
            if n < scale:
                continue
            starts = np.arange(0, n - scale + 1)
            patches = np.stack([dsp.normalize_patch(lm[s:s + scale]) for s in starts])
            sims = patches @ self.mats[scale].T
            for ti, (sid, _direction, _name) in enumerate(self.meta[scale]):
                di = self._sound_index[sid]
                best[starts, di] = np.maximum(best[starts, di], sims[:, ti])
        if n_sounds == 1:
            top1 = best[:, 0]
            top2 = np.full(n, -1.0, dtype=np.float32)
            top1_idx = np.zeros(n, dtype=np.int64)
        else:
            part = np.argpartition(best, -2, axis=1)
            top1_idx = part[:, -1]
            top2_idx = part[:, -2]
            rows = np.arange(n)
            top1 = best[rows, top1_idx]
            top2 = best[rows, top2_idx]
        top1_ids = np.asarray([self.sound_ids[i] for i in top1_idx], dtype=np.int32)
        return top1.astype(np.float32), top2.astype(np.float32), top1_ids

    def analyze_waveform(
        self,
        x: np.ndarray,
        sr: int = C.SR,
        sensitivity: str = C.DEFAULT_SENSITIVITY,
        limit: int = 6,
        source: str = "browser",
    ) -> list[dict[str, Any]]:
        """Recognise item sounds in a waveform and return accepted events."""
        if len(x) == 0:
            return []
        if sensitivity not in C.SENSITIVITY:
            sensitivity = C.DEFAULT_SENSITIVITY
        th = C.SENSITIVITY[sensitivity]
        x = dsp.prepare(np.asarray(x), sr, for_template=False)
        if len(x) < int(C.SR * 0.11) or float(np.max(np.abs(x))) < 1e-4:
            return []
        lm = dsp.logmel(x)
        if lm.shape[0] < min(C.SCALES):
            return []
        top1, top2, top1_ids = self.frame_scores(lm)
        gap = top1 - top2
        events = self._collect_candidates(lm, top1, gap, top1_ids, th)
        events.sort(key=lambda e: (e["score"], e["confidence"]), reverse=True)
        for e in events:
            e["source"] = source
        return events[:limit]

    # ----------------------------------------------------------- candidates
    def _collect_candidates(
        self,
        lm: np.ndarray,
        top1: np.ndarray,
        gap: np.ndarray,
        top1_ids: np.ndarray,
        th: dict[str, Any],
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        cand: dict[str, Any] | None = None
        quiet = 0
        min_score = float(th["min_score"])
        min_gap = float(th["min_gap"])
        for f in range(len(top1)):
            ok = top1[f] >= min_score and gap[f] >= min_gap
            if ok:
                sid = int(top1_ids[f])
                if cand is not None and cand["sid"] != sid:
                    ev = self._finish(lm, cand, th)
                    if ev:
                        events.append(ev)
                    cand = None
                if cand is None:
                    cand = {
                        "sid": sid, "start": f, "end": f, "peak": 0.0,
                        "peak_gap": 0.0, "mass": 0.0, "votes": 0, "peak_f": f,
                    }
                cand["end"] = f
                cand["votes"] += 1
                cand["mass"] += max(0.0, float(top1[f]) - 0.5)
                if top1[f] > cand["peak"]:
                    cand["peak"] = float(top1[f])
                    cand["peak_gap"] = float(gap[f])
                    cand["peak_f"] = f
                quiet = 0
            else:
                quiet += 1
                if cand is not None and quiet >= C.CANDIDATE_RELEASE_FRAMES:
                    ev = self._finish(lm, cand, th)
                    if ev:
                        events.append(ev)
                    cand = None
        if cand is not None:
            ev = self._finish(lm, cand, th)
            if ev:
                events.append(ev)
        return self._merge(events)

    def _finish(
        self,
        lm: np.ndarray,
        cand: dict[str, Any],
        th: dict[str, Any],
    ) -> dict[str, Any] | None:
        strong = (
            cand["peak"] >= float(th["strong_score"])
            and cand["peak_gap"] >= float(th["strong_gap"])
        )
        persistent = (
            cand["peak"] >= float(th["persistent_score"])
            and cand["peak_gap"] >= float(th["persistent_gap"])
            and cand["mass"] >= float(th["persistent_mass"])
            and cand["votes"] >= int(th["persistent_votes"])
        )
        if not (strong or persistent):
            return None

        direction, ref_name, up_score, down_score = self._direction(lm, cand["sid"], cand["start"], cand["end"])
        if direction is None and abs(up_score - down_score) < 0.015:
            direction = None

        # Item sounds are short (the longest reference is ~0.7 s).  A candidate
        # that stays on top for >1 s is a sustained tone / music bed / fan, not
        # an item.  This is the main guard against "it hears music all the time".
        duration = (cand["end"] - cand["start"] + 1) * C.FRAME_SEC
        if ref_name:
            ref_frames = int(self.library.ref_end_frames.get(ref_name, 0))
            plausible = min(
                C.MAX_CANDIDATE_SEC,
                max(0.45, ref_frames * C.FRAME_SEC * 1.35 + 0.2),
            )
            if duration > C.MAX_CANDIDATE_SEC:
                return None
            if duration > 0.9 and cand["peak"] < float(th.get("long_peak", 0.92)):
                return None
            if duration > plausible and cand["peak"] < 0.97:
                return None

        s = float(np.clip((cand["peak"] - 0.50) / 0.45, 0.0, 1.0))
        g = float(np.clip(cand["peak_gap"] / 0.35, 0.0, 1.0))
        v = float(np.clip(cand["votes"] / 8.0, 0.0, 1.0))
        confidence = (0.52 * s + 0.30 * g + 0.18 * v) * (0.72 + 0.28 * s)
        # A very strong peak is inherently confident; don't let a one-frame
        # event look weak just because votes is small.
        confidence = max(confidence, min(0.96, (cand["peak"] - 0.80) * 3.0 + 0.55))
        confidence = float(np.clip(confidence, 0.0, 1.0))
        return {
            "soundId": int(cand["sid"]),
            "direction": direction,
            "ref": ref_name,
            "score": round(float(cand["peak"]), 4),
            "gap": round(float(cand["peak_gap"]), 4),
            "confidence": round(confidence, 4),
            "votes": int(cand["votes"]),
            "start": round(cand["start"] * C.FRAME_SEC, 3),
            "end": round(cand["end"] * C.FRAME_SEC, 3),
            "peakTime": round(cand["peak_f"] * C.FRAME_SEC, 3),
            "duration": round(duration, 3),
            "refDuration": round(
                int(self.library.ref_end_frames.get(ref_name, 0)) * C.FRAME_SEC, 3
            ),
            "startFrame": int(cand["start"]),
            "endFrame": int(cand["end"]),
            "peakFrame": int(cand["peak_f"]),
        }

    def _direction(
        self, lm: np.ndarray, sid: int, start_f: int, end_f: int
    ) -> tuple[str | None, str, float, float]:
        """Return (direction, best ref, best up score, best down score)."""
        scores = {"up": (-1.0, ""), "down": (-1.0, "")}
        for (psid, scale), group in self._sound_by_scale.items():
            if psid != sid:
                continue
            lo = max(0, start_f - scale + 1)
            hi = min(end_f + 1, lm.shape[0] - scale + 1)
            if hi <= lo:
                continue
            starts = np.arange(lo, hi)
            patches = np.stack([dsp.normalize_patch(lm[s:s + scale]) for s in starts])
            sims = patches @ np.stack([t.vec for t in group]).T
            col_max = sims.max(axis=0)
            for ti, t in enumerate(group):
                if float(col_max[ti]) > scores[t.direction][0]:
                    scores[t.direction] = (float(col_max[ti]), t.name)
        up, down = scores["up"], scores["down"]
        if up[0] < 0 and down[0] < 0:
            return None, "", -1.0, -1.0
        if up[0] >= down[0]:
            direction = "up" if up[0] - down[0] >= 0.015 else None
            return direction, up[1] or down[1], up[0], down[0]
        direction = "down" if down[0] - up[0] >= 0.015 else None
        return direction, down[1] or up[1], up[0], down[0]

    @staticmethod
    def _merge(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Merge duplicates and drop short decay-tail matches.

        The reference bank contains a few short, generic "component" sounds.
        The decay tail of a longer item can match one of them.  When a longer
        detection starts earlier and the short one starts inside its tail, the
        short one is an echo, not a second item.
        """
        if not events:
            return []
        events = sorted(events, key=lambda e: (e["start"], -float(e.get("duration", 0))))
        out: list[dict[str, Any]] = []
        for ev in events:
            dur = float(ev.get("duration", 0))
            skip = False
            for prev in list(out):
                if ev["soundId"] == prev["soundId"] and ev["start"] - prev["start"] < C.EVENT_MERGE_SEC:
                    if ev["score"] > prev["score"]:
                        out.remove(prev)
                        out.append(ev)
                    skip = True
                    break
                prev_dur = float(prev.get("duration", 0))
                starts_in_tail = (
                    ev["start"] >= prev["start"] - 0.06
                    and ev["start"] <= prev["start"] + prev_dur + C.NMS_TAIL_GAP_SEC
                )
                if (
                    ev["soundId"] != prev["soundId"]
                    and starts_in_tail
                    and dur < prev_dur * C.NMS_DURATION_RATIO
                    and ev["score"] <= prev["score"] + C.NMS_SCORE_TOLERANCE
                ):
                    skip = True
                    break
            if skip:
                continue
            # A longer detection that arrives later can also invalidate a short
            # earlier echo that was already accepted.
            for prev in list(out):
                if prev["soundId"] == ev["soundId"]:
                    continue
                prev_dur = float(prev.get("duration", 0))
                if (
                    dur > prev_dur
                    and prev["start"] >= ev["start"] - 0.06
                    and prev["start"] <= ev["start"] + dur + C.NMS_TAIL_GAP_SEC
                    and prev_dur < dur * C.NMS_DURATION_RATIO
                    and prev["score"] <= ev["score"] + C.NMS_SCORE_TOLERANCE
                ):
                    out.remove(prev)
            out.append(ev)
        return out
