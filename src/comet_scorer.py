"""
comet_scorer.py
---------------
Thin wrapper around the Unbabel COMET library.

The model (wmt22-cometkiwi-da) is a reference-free quality-estimation model
that takes source + hypothesis pairs and outputs a score in roughly [-1, 1].
We rescale the output to [0, 100] for display.

The model is downloaded once and cached by the COMET library in
~/.cache/huggingface/hub.  After that, the application works offline.

Public API
----------
load_model()                          -> CometModel   (call once at startup)
score_segments(segments, model)       -> list[float]  (0–100)
"""

import logging
from typing import Any

import torch

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model identifier
# ---------------------------------------------------------------------------
MODEL_NAME = "Unbabel/wmt22-cometkiwi-da"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_model() -> Any:
    """
    Download (if necessary) and load the wmt22-cometkiwi-da COMET model.

    Returns the loaded CometModel instance.  Call this once at application
    startup and pass the result into score_segments().

    The function automatically selects GPU if PyTorch detects one; otherwise
    it falls back to CPU.
    """
    from comet import download_model, load_from_checkpoint  # type: ignore

    logger.info("Downloading / locating COMET model: %s", MODEL_NAME)
    model_path = download_model(MODEL_NAME)

    logger.info("Loading COMET model from: %s", model_path)
    model = load_from_checkpoint(model_path)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    logger.info("COMET model loaded — running on %s", device.upper())

    # Move model to the chosen device
    model = model.to(device)

    return model


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def score_segments(segments: list[dict], model: Any) -> list[float]:
    """
    Score a list of translation-unit dicts with the COMET quality-estimation
    model.

    Parameters
    ----------
    segments : list[dict]
        Each dict must contain at least "source" and "target" string fields.
    model : CometModel
        The loaded COMET model returned by load_model().

    Returns
    -------
    list[float]
        Scores in the range [0, 100], one per segment.
        Segments with an empty target receive a score of 0.
    """
    if not segments:
        return []

    scores: list[float] = []
    data: list[dict]    = []
    empty_indices: set[int] = set()

    # Separate empty-target segments (they would confuse the model)
    for i, seg in enumerate(segments):
        if not seg.get("target", "").strip():
            empty_indices.add(i)
        else:
            data.append({
                "src": seg["source"],
                "mt":  seg["target"],
            })

    if data:
        # COMET predict returns a named tuple with .scores (per-segment)
        # and .system_score (corpus level).
        prediction = model.predict(data, batch_size=8, gpus=1 if torch.cuda.is_available() else 0)
        raw_scores: list[float] = prediction.scores
    else:
        raw_scores = []

    # Interleave empty-target placeholders back into the result list
    raw_iter = iter(raw_scores)
    for i in range(len(segments)):
        if i in empty_indices:
            scores.append(0.0)
        else:
            raw = next(raw_iter)
            # wmt22-cometkiwi-da outputs values roughly in [0, 1].
            # Scale to 0-100 and clamp.
            scores.append(round(min(max(raw * 100, 0.0), 100.0), 2))

    return scores
