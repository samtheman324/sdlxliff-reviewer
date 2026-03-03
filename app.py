"""
app.py
------
SDLXLIFF Post-Editor — Flask application entry point.

Runs on http://localhost:5001 (port 5001 avoids conflict with a translation
service that may be running on port 5000).

Routes
------
GET  /                      Upload page
POST /upload                Receive SDLXLIFF, parse, score, save to JSON file, store ID in session
GET  /review                Review interface (reads segments from JSON file via session ID)
POST /save                  Apply edits, write SDLXLIFF, delete temp JSON, return download link
GET  /download/<filename>   Serve the exported file
GET  /model_status          JSON endpoint: COMET model loading status
"""

import json
import logging
import os
import threading
import uuid
from pathlib import Path

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "sdlxliff-post-editor-dev-key-change-me")

BASE_DIR    = Path(__file__).parent
UPLOAD_DIR  = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

# Maximum upload size: 64 MB
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024

# ---------------------------------------------------------------------------
# COMET model — loaded once in a background thread so the server starts fast
# ---------------------------------------------------------------------------

_comet_model   = None          # will hold the loaded CometModel
_model_status  = "loading"     # "loading" | "ready" | "error"
_model_error   = ""


def _load_comet_async() -> None:
    """Load the COMET model in a background thread."""
    global _comet_model, _model_status, _model_error
    try:
        from src.comet_scorer import load_model
        _comet_model  = load_model()
        _model_status = "ready"
        logger.info("COMET model ready.")
    except Exception as exc:
        _model_status = "error"
        _model_error  = str(exc)
        logger.exception("Failed to load COMET model: %s", exc)


# Kick off model loading immediately when the module is imported
_loader_thread = threading.Thread(target=_load_comet_async, daemon=True)
_loader_thread.start()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_filename(filename: str) -> str:
    """Return a sanitised filename (no directory traversal)."""
    return Path(filename).name


def _unique_path(directory: Path, original_name: str) -> Path:
    """Return a unique path inside *directory* based on a UUID prefix."""
    stem   = Path(original_name).stem
    suffix = Path(original_name).suffix or ".sdlxliff"
    return directory / f"{uuid.uuid4().hex}_{stem}{suffix}"


def _session_data_path(session_id: str) -> Path:
    """Return the path of the server-side JSON file for a given session ID."""
    return UPLOAD_DIR / f"session_{session_id}.json"


def _save_session_data(session_id: str, data: dict) -> None:
    """Persist session data as a JSON file on disk."""
    path = _session_data_path(session_id)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    logger.info("Session data written: %s", path)


def _load_session_data(session_id: str) -> dict | None:
    """Load session data from disk; returns None if the file is missing."""
    path = _session_data_path(session_id)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _delete_session_data(session_id: str) -> None:
    """Remove the server-side JSON file for a session ID (best-effort)."""
    path = _session_data_path(session_id)
    try:
        path.unlink(missing_ok=True)
        logger.info("Session data deleted: %s", path)
    except OSError as exc:
        logger.warning("Could not delete session data %s: %s", path, exc)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Render the upload / landing page."""
    return render_template("review.html", view="upload")


@app.route("/model_status")
def model_status():
    """Return the COMET model loading status as JSON."""
    return jsonify({"status": _model_status, "error": _model_error})


@app.route("/upload", methods=["POST"])
def upload():
    """
    Accept an uploaded SDLXLIFF file, parse it, run COMET scoring (if ready),
    save segments to a server-side JSON file, store only its ID in the session
    cookie, then redirect to /review.
    """
    if "file" not in request.files:
        return jsonify({"error": "No file part in the request"}), 400

    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "No file selected"}), 400

    # Save the upload
    original_name = _safe_filename(f.filename)
    save_path     = _unique_path(UPLOAD_DIR, original_name)
    f.save(save_path)
    logger.info("Saved upload: %s", save_path)

    # Parse
    try:
        from src.sdlxliff_parser import parse_sdlxliff
        segments = parse_sdlxliff(str(save_path))
    except Exception as exc:
        logger.exception("Parse error: %s", exc)
        return jsonify({"error": f"Failed to parse SDLXLIFF: {exc}"}), 500

    # Score — only if COMET model is ready
    scores: list[float] = []
    if _model_status == "ready" and _comet_model is not None:
        try:
            from src.comet_scorer import score_segments
            scores = score_segments(segments, _comet_model)
        except Exception as exc:
            logger.exception("Scoring error: %s", exc)
            scores = [0.0] * len(segments)
    else:
        scores = [0.0] * len(segments)

    # Attach scores to segments and initialise approval state
    for seg, score in zip(segments, scores):
        seg["score"]    = score
        seg["approved"] = score >= 85  # auto-approve high-quality segments
        seg["flagged"]  = False

    # Persist segments to a server-side JSON file so the cookie stays tiny.
    # Only the short UUID is stored in the session cookie.
    session_id = uuid.uuid4().hex
    _save_session_data(session_id, {
        "segments":      segments,
        "original_path": str(save_path),
        "filename":      original_name,
    })
    session["session_id"] = session_id

    return redirect(url_for("review"))


@app.route("/review")
def review():
    """Render the segment review interface."""
    session_id = session.get("session_id")
    if not session_id:
        return redirect(url_for("index"))

    data = _load_session_data(session_id)
    if data is None:
        # JSON file missing (server restart or manual cleanup) — start over
        session.clear()
        return redirect(url_for("index"))

    segments = data["segments"]
    filename = data.get("filename", "document.sdlxliff")

    return render_template(
        "review.html",
        view="review",
        segments=segments,
        filename=filename,
        model_status=_model_status,
    )


@app.route("/save", methods=["POST"])
def save():
    """
    Accept edited segment JSON from the browser, write the output SDLXLIFF,
    delete the temporary session JSON file, and return a download link.

    Expected request body (JSON):
        { "segments": [ {"id": "...", "target": "...", "approved": true, "flagged": false}, … ] }
    """
    payload = request.get_json(force=True, silent=True)
    if not payload or "segments" not in payload:
        return jsonify({"error": "Invalid payload"}), 400

    session_id = session.get("session_id")
    if not session_id:
        return jsonify({"error": "No active session — please re-upload the file"}), 400

    data = _load_session_data(session_id)
    if data is None:
        return jsonify({"error": "Session data not found — please re-upload the file"}), 400

    original_path = data.get("original_path")
    if not original_path or not Path(original_path).exists():
        return jsonify({"error": "Original SDLXLIFF file not found on server"}), 400

    edited_segments = payload["segments"]
    original_filename = data.get("filename", "output.sdlxliff")
    stem     = Path(original_filename).stem
    out_name = f"{stem}_reviewed.sdlxliff"
    out_path = UPLOAD_DIR / f"{uuid.uuid4().hex}_{out_name}"

    try:
        from src.sdlxliff_parser import write_sdlxliff
        write_sdlxliff(original_path, edited_segments, str(out_path))
    except Exception as exc:
        logger.exception("Write error: %s", exc)
        return jsonify({"error": f"Failed to write SDLXLIFF: {exc}"}), 500

    # Clean up the temporary session JSON now that the export is done
    _delete_session_data(session_id)
    session.pop("session_id", None)

    download_url = url_for("download", filename=out_path.name, _external=False)
    logger.info("Exported reviewed file: %s", out_path)

    return jsonify({"download_url": download_url, "filename": out_name})


@app.route("/download/<filename>")
def download(filename: str):
    """Serve an exported file from the uploads directory."""
    # Guard against directory traversal
    safe = Path(filename).name
    return send_from_directory(UPLOAD_DIR, safe, as_attachment=True)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=False)
