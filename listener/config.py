"""Configuration and calibration constants for the ABI sound listener.

The pipeline is deliberately dependency-light: numpy + scipy for DSP, soundfile
for decoding OGG/WAV.  No ML runtime, no network calls.
"""
from __future__ import annotations

import os

# --------------------------------------------------------------------- audio
SR = 48000
N_FFT = 1024
HOP = 256
N_MELS = 64
FMIN = 40.0
FMAX = 16000.0
FRAME_SEC = HOP / SR

# Template patch lengths in STFT frames (43, 64, 149 ms).  The short ones are
# only used for reference sounds shorter than ~160 ms.
SCALES = (8, 12, 24)

# ------------------------------------------------------------------ templates
TEMPLATE_CACHE_VERSION = 4
CACHE_DIR_NAME = "cache"
CACHE_FILE = f"templates_v{TEMPLATE_CACHE_VERSION}.npz"

# --------------------------------------------------------------- sensitivity
# Acceptance rules for the temporal matcher.  "balanced" is the default.
#
# strong      : a single very confident patch run is enough
# persistent  : slightly weaker, but must stay above the threshold for a while
SENSITIVITY = {
    "precise": {
        "label": "Осторожный",
        "description": "Минимум ложных срабатываний. Может пропустить тихий звук.",
        "min_score": 0.55,
        "min_gap": 0.06,
        "strong_score": 0.90,
        "strong_gap": 0.06,
        "persistent_score": 0.84,
        "persistent_gap": 0.28,
        "persistent_mass": 2.0,
        "persistent_votes": 3,
        "long_peak": 0.95,
    },
    "balanced": {
        "label": "Баланс",
        "description": "Рекомендуемый режим для игры в наушниках.",
        "min_score": 0.50,
        "min_gap": 0.06,
        "strong_score": 0.86,
        "strong_gap": 0.08,
        "persistent_score": 0.78,
        "persistent_gap": 0.22,
        "persistent_mass": 1.0,
        "persistent_votes": 3,
        "long_peak": 0.92,
    },
    "sensitive": {
        "label": "Чувствительный",
        "description": "Ловит тихие и частично перекрытые звуки. Больше кандидатов.",
        "min_score": 0.50,
        "min_gap": 0.05,
        "strong_score": 0.80,
        "strong_gap": 0.10,
        "persistent_score": 0.74,
        "persistent_gap": 0.18,
        "persistent_mass": 0.8,
        "persistent_votes": 2,
        "long_peak": 0.88,
    },
}
DEFAULT_SENSITIVITY = "balanced"

# Frames of silence before a candidate is finalised (~107 ms).
CANDIDATE_RELEASE_FRAMES = 20
# A single item sound is short, but a few references carry a long reverb tail
# (up to ~1.3 s).  A candidate spanning the whole window with only a mediocre
# score is a sustained note / fan / music bed, not an item.
MAX_CANDIDATE_SEC = 1.55
# Live tracker: a 1-3 frame onset is not a complete item sound.
MIN_LIVE_EVENT_SEC = 0.035
# Ignore duplicate candidates of the same sound closer than this (seconds).
EVENT_MERGE_SEC = 0.18
# A short decay-tail can match a different (short) item.  If two detections
# start within the tail/gap of an earlier longer detection, drop the short one.
NMS_TAIL_GAP_SEC = 0.20
NMS_DURATION_RATIO = 0.45
NMS_SCORE_TOLERANCE = 0.15
# Tracker-level echo suppression for the same situation across windows.
ECHO_WINDOW_SEC = 1.60
# A short detection this soon after a different sound is usually its decay tail.
ECHO_SHORT_SEC = 0.18

# ------------------------------------------------------------------- capture
# Executable names are matched case-insensitively.  UAGame.exe is the actual
# Unreal process that produces game audio; GameLoader.exe is its launcher.
GAME_EXE_HINTS = (
    "uagame.exe",
    "gameloader.exe",
    "arena_breakout_infinite_launcher.exe",
)
GAME_PATH_HINTS = ("abinf", "arena breakout", "arena_breakout")

# Live engine
LIVE_WINDOW_SEC = 1.35
LIVE_STEP_SEC = 0.25
LIVE_RING_SEC = 4.0
LIVE_POLL_MS = 500
HIT_CONFIRM_WINDOW_SEC = 1.0
HIT_COOLDOWN_SEC = 1.6
HIT_STRONG_SCORE = 0.94
HIT_STRONG_GAP = 0.18
# A complete, long-enough event can be emitted immediately even if its gap is
# not huge; this makes a single browser chunk useful.
HIT_IMMEDIATE_SEC = 0.18
HIT_IMMEDIATE_SCORE = 0.90
HIT_IMMEDIATE_GAP = 0.15

# Upload limits
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_UPLOAD_SEC = 90.0
MAX_ANALYZE_SEC = 40.0

# --------------------------------------------------------------- presentation
SOUND_LABELS = {
    "Item_Acc_Med_Comp": "Медицинские компоненты",
    "Item_Coin": "Монеты",
    "Item_Container_Big_Metal": "Большой металлический контейнер",
    "Item_Container_Small_Metal": "Малый металлический контейнер",
    "Item_Food_Bag": "Пакет с едой",
    "Item_Glass": "Стекло",
    "Item_GoldChain": "Золотая цепь",
    "Item_Misc_Big_Blunt": "Крупный тупой предмет",
    "Item_Misc_Big_Paper": "Крупная бумага",
    "Item_Misc_Big_Wood": "Крупное дерево",
    "Item_Misc_ElectronicDevice": "Электронное устройство",
    "Item_Misc_Med_Comp": "Медицинские компоненты",
    "Item_Misc_Med_Fabric": "Ткань",
    "Item_Misc_Med_Glass": "Стекло (среднее)",
    "Item_Misc_Med_Metal_Blunt": "Металл (тупой)",
    "Item_Misc_Med_Metal_Crisp": "Металл (звонкий)",
    "Item_Misc_Med_Paper": "Бумага",
    "Item_Misc_Med_Statue": "Статуэтка",
    "Item_Misc_Med_Wood_Clock": "Деревянные часы",
    "Item_Misc_Med_Wood": "Дерево",
    "Item_Misc_Small_Comp": "Малые компоненты",
    "Item_Misc_Small_Fabric": "Малая ткань",
    "Item_Misc_Small_Glass": "Малое стекло",
    "Item_Misc_Small_Metal_Blunt": "Малый металл (тупой)",
    "Item_Misc_Small_Metal_Crisp": "Малый металл (звонкий)",
    "Item_Misc_Small_Paper": "Малая бумага",
    "Item_Misc_Small_Wood": "Малое дерево",
    "Prop_Acc_Battery_Small": "Батарейка",
    "Prop_Acc_Clock": "Часы",
    "Prop_Acc_Concrete": "Бетон",
    "Prop_Acc_Fuel": "Топливо",
    "Prop_Acc_PC": "Компьютер",
    "Prop_Acc_Plastic_Large": "Крупный пластик",
    "Prop_Acc_Plastic_Small": "Малый пластик",
    "Prop_Acc_Radio": "Радио",
    "Prop_Acc_Statue": "Статуя",
    "Prop_Acc_Teapot": "Чайник",
    "Prop_Acc_Tech_Small": "Малая техника",
}

RARITY_NAMES = {
    1: "Обычный",
    2: "Необычный",
    3: "Редкий",
    4: "Эпический",
    5: "Легендарный",
    6: "Мифический",
}

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFERENCE_DIR = os.path.join(BASE_DIR, "reference")
CATALOG_PATH = os.path.join(BASE_DIR, "catalog.json")
STATIC_DIR = os.path.join(BASE_DIR, "static")
CACHE_DIR = os.path.join(BASE_DIR, CACHE_DIR_NAME)
