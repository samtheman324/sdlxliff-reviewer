# SDLXLIFF Post-Editor

A standalone Flask web application for reviewing LLM-translated SDLXLIFF files
with automatic quality scoring powered by the **COMET wmt22-cometkiwi-da**
reference-free quality-estimation model.

---

## Features

| Feature | Detail |
|---|---|
| SDLXLIFF parsing | Full namespace-preserving parse with `lxml` |
| Quality scoring | COMET wmt22-cometkiwi-da (0–100 scale) |
| Inline editing | Edit any translation directly in the browser table |
| Approval workflow | Approve / Flag segments individually or all at once |
| Auto-approve | Segments scoring ≥ 85 are approved automatically on load |
| Dark-mode UI | Single-file template, no external CSS dependencies |
| Round-trip export | Edits written back to valid SDLXLIFF preserving all SDL metadata |
| Offline operation | Works offline after the first model download (~1.5 GB) |

---

## Requirements

- Python 3.9+
- PyTorch (CPU or CUDA)

---

## Setup

### 1. Clone / copy the project

```
cd sdlxliff-reviewer
```

### 2. (Optional but recommended) Create a virtual environment

```
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies

```
pip install -r requirements.txt
```

> **Note on PyTorch:** the `torch` package in `requirements.txt` installs the
> CPU build from PyPI. If you have an NVIDIA GPU and want faster scoring,
> install the CUDA build first by following the instructions at
> <https://pytorch.org/get-started/locally/> before running the above command.

### 4. Run the application

```
python app.py
```

The server starts on **http://localhost:5001**.

On first launch the COMET model (~1.5 GB) is downloaded automatically into
`~/.cache/huggingface/hub/` and cached for all future runs. A loading
indicator appears in the top-right corner of the UI while the model warms up.

---

## Usage

1. Open **http://localhost:5001** in your browser.
2. Drag-and-drop or browse for an `.sdlxliff` file.
3. Click **Upload & Score** — parsing and COMET scoring run server-side.
4. The review table opens with:
   - Source text (read-only, left column)
   - Translation (editable inline, centre column)
   - COMET score badge (colour-coded green / yellow / red)
   - Status badge (Approved / Needs Review / Flagged)
   - Action buttons: ✅ Approve · ✏️ Edit · 🚩 Flag
5. Use the **All / Approved / Needs Review / Flagged** filter tabs to focus on
   specific segments.
6. When satisfied, click **Export SDLXLIFF** — the browser downloads a new
   `.sdlxliff` file with:
   - Updated `<target>` content for every edited segment
   - `state="translated"` for approved segments
   - `state="needs-review"` for flagged / unapproved segments
   - All original SDL namespaces, IDs and metadata intact

---

## Project structure

```
sdlxliff-reviewer/
├── app.py                  Flask application (routes, startup)
├── requirements.txt        Python dependencies
├── src/
│   ├── __init__.py
│   ├── sdlxliff_parser.py  lxml-based SDLXLIFF parse + write-back
│   └── comet_scorer.py     COMET model loading + segment scoring
├── templates/
│   └── review.html         Single-file dark-mode UI (HTML + CSS + JS)
└── uploads/                Uploaded originals + exported reviews (auto-created)
```

---

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | hard-coded dev key | Flask session signing key — **change in production** |

To change the port, edit the last line of `app.py`:

```python
app.run(host="127.0.0.1", port=5001, debug=False)
```

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| "COMET error" pill in top-right | Model download failed or `unbabel-comet` not installed | Run `pip install unbabel-comet` and check internet connectivity on first run |
| Scores all show `—` | COMET still loading | Wait until the pill shows "COMET ready", then re-upload |
| Export downloads empty file | Session expired or server restarted between upload and export | Re-upload the file |
| `lxml` parse error | File is not a valid SDLXLIFF / XLIFF | Ensure the file was exported directly from Trados Studio |
