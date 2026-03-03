"""
sdlxliff_parser.py
------------------
Parses and writes back SDL XLIFF (SDLXLIFF) files using lxml so that all
SDL-specific namespaces, processing instructions and metadata are preserved
exactly as received from Trados Studio.

Segment granularity
-------------------
Trados Studio splits paragraphs into individual segments using
  <mrk mtype="seg" mid="N"> … </mrk>
elements inside each <source> / <target>.  A single <trans-unit> (paragraph)
can contain many such segments.  This parser extracts each <mrk mtype="seg">
pair as a separate entry so the review table matches Trados segment-by-segment.

Segment IDs are stored as  "<tu_id>:<mid>"  so they are globally unique across
the document even when `mid` values restart for each trans-unit.

Public API
----------
parse_sdlxliff(path)                        -> list[dict]
write_sdlxliff(original_path, segments, output_path)
"""

from lxml import etree

# ---------------------------------------------------------------------------
# Namespace constants
# ---------------------------------------------------------------------------
SDL_NS   = "http://sdl.com/FileTypes/SdlXliff/1.0"
XLIFF_NS = "urn:oasis:names:tc:xliff:document:1.2"

MRK_TAG     = f"{{{XLIFF_NS}}}mrk"
SEG_DEFS    = f"{{{SDL_NS}}}seg-defs"
SDL_SEG_TAG = f"{{{SDL_NS}}}seg"


def _clark(ns: str, tag: str) -> str:
    """Return a Clark-notation tag string: {namespace}tag"""
    return f"{{{ns}}}{tag}"


# ---------------------------------------------------------------------------
# SDL conf ↔ display state helpers
# ---------------------------------------------------------------------------

# Trados conf values → simple display state used in the review UI
_CONF_TO_STATE = {
    "ApprovedTranslation": "final",
    "ApprovedSignOff":     "final",
    "Translated":          "translated",
    "Draft":               "draft",
    "RejectedTranslation": "needs-review",
    "RejectedSignOff":     "needs-review",
    "Unspecified":         "",
}


def _conf_to_state(conf: str) -> str:
    return _CONF_TO_STATE.get(conf, conf.lower() if conf else "")


def _approved_to_conf(approved: bool, flagged: bool) -> str:
    if approved:
        return "ApprovedTranslation"
    if flagged:
        return "RejectedTranslation"
    return "Draft"


# ---------------------------------------------------------------------------
# Text extraction helpers
# ---------------------------------------------------------------------------

def _mrk_text(el) -> str:
    """
    Recursively collect all text content inside an element, including text
    inside nested inline elements (<g>, <ph>, <x/>, nested <mrk>, …).
    This gives the plain-text rendition of a segment.
    """
    if el is None:
        return ""
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for child in el:
        parts.append(_mrk_text(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _seg_mrks(container_el) -> list:
    """
    Return all direct and nested <mrk mtype="seg"> elements found inside
    *container_el*, preserving document order.
    """
    return [m for m in container_el.iter(MRK_TAG) if m.get("mtype") == "seg"]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def parse_sdlxliff(path: str) -> list[dict]:
    """
    Parse an SDLXLIFF file and return a flat list of segment dicts.

    Trados Studio stores individual segments as <mrk mtype="seg" mid="N">
    elements inside each <trans-unit>'s <source> and <target>.  This function
    extracts each such pair as a separate entry.

    If a <trans-unit> contains no <mrk mtype="seg"> markers (e.g. locked or
    structural units) the whole unit is treated as a single segment as a
    fallback — but empty-source units are always skipped.

    Each returned dict has:
        id     – "<tu_id>:<mid>" (or just "<tu_id>" for the no-mrk fallback)
        source – plain-text content of the source segment / mrk
        target – plain-text content of the matching target mrk (or "")
        state  – simplified state derived from <sdl:seg conf="…">
    """
    tree = etree.parse(path)
    root = tree.getroot()

    segments: list[dict] = []

    for tu in root.iter(_clark(XLIFF_NS, "trans-unit")):
        tu_id     = tu.get("id", "")
        
        # In SDLXLIFF, fine-grained segment markers (<mrk mtype="seg">) live in
        # <seg-source> not <source>, while targets live in <target>.
        seg_src_el = tu.find(_clark(XLIFF_NS, "seg-source"))
        source_el  = tu.find(_clark(XLIFF_NS, "source"))
        target_el  = tu.find(_clark(XLIFF_NS, "target"))

        search_el = seg_src_el if seg_src_el is not None else source_el
        if search_el is None:
            continue

        # Build mid → conf lookup from <sdl:seg-defs>
        conf_map: dict[str, str] = {}
        seg_defs_el = tu.find(SEG_DEFS)
        if seg_defs_el is not None:
            for sdl_seg in seg_defs_el.findall(SDL_SEG_TAG):
                mid  = sdl_seg.get("id", "")
                conf = sdl_seg.get("conf", "")
                conf_map[mid] = conf

        # Collect all source <mrk mtype="seg"> in document order
        source_mrks = _seg_mrks(search_el)

        if not source_mrks:
            # ── Fallback: no segment markers — whole trans-unit = one segment ──
            src_text = _mrk_text(search_el)
            if not src_text.strip():
                continue
            tgt_text = _mrk_text(target_el) if target_el is not None else ""
            state    = target_el.get("state", "") if target_el is not None else ""
            segments.append({
                "id":     tu_id,
                "source": src_text,
                "target": tgt_text,
                "state":  state,
            })
            continue

        # ── Main path: extract individual <mrk mtype="seg"> segments ──

        # Build mid → target <mrk> lookup
        tgt_mrk_map: dict[str, object] = {}
        if target_el is not None:
            for m in _seg_mrks(target_el):
                tgt_mrk_map[m.get("mid", "")] = m

        for src_mrk in source_mrks:
            mid      = src_mrk.get("mid", "")
            src_text = _mrk_text(src_mrk)

            # Skip empty / whitespace-only source segments
            if not src_text.strip():
                continue

            tgt_mrk  = tgt_mrk_map.get(mid)
            tgt_text = _mrk_text(tgt_mrk) if tgt_mrk is not None else ""
            conf     = conf_map.get(mid, "")
            state    = _conf_to_state(conf)

            segments.append({
                "id":     f"{tu_id}:{mid}",
                "source": src_text,
                "target": tgt_text,
                "state":  state,
            })

    return segments


# ---------------------------------------------------------------------------
# Writing back
# ---------------------------------------------------------------------------

def write_sdlxliff(original_path: str, segments: list[dict], output_path: str) -> None:
    """
    Write a modified copy of the SDLXLIFF file to *output_path*.

    For every segment in *segments* the function:
      1. Locates the matching <mrk mtype="seg" mid="…"> in <target> (using the
         "<tu_id>:<mid>" segment ID) and replaces its plain-text content.
      2. Sets the matching <sdl:seg conf="…"> attribute:
           approved  → "ApprovedTranslation"
           flagged   → "RejectedTranslation"
           otherwise → "Draft"
      3. For segments without mrk markers (fallback case, ID = tu_id only),
         falls back to replacing the whole <target> text and its state attr.

    All SDL metadata, namespaces, IDs, processing instructions and non-target
    XML structure are preserved verbatim from the original file.
    """
    # Build a lookup keyed on the segment id stored by parse_sdlxliff
    seg_map: dict[str, dict] = {s["id"]: s for s in segments}

    # Parse the original into a mutable tree
    parser = etree.XMLParser(remove_blank_text=False)
    tree   = etree.parse(original_path, parser)
    root   = tree.getroot()

    for tu in root.iter(_clark(XLIFF_NS, "trans-unit")):
        tu_id     = tu.get("id", "")
        target_el = tu.find(_clark(XLIFF_NS, "target"))

        # ── Detect whether this TU uses <mrk mtype="seg"> markers ──
        seg_src_el  = tu.find(_clark(XLIFF_NS, "seg-source"))
        source_el   = tu.find(_clark(XLIFF_NS, "source"))
        search_el   = seg_src_el if seg_src_el is not None else source_el
        source_mrks = _seg_mrks(search_el) if search_el is not None else []

        if not source_mrks:
            # ── Fallback: whole-unit segment, ID = tu_id ──
            seg = seg_map.get(tu_id)
            if seg is None:
                continue

            if target_el is None:
                target_el = etree.SubElement(tu, _clark(XLIFF_NS, "target"))

            approved  = seg.get("approved", False)
            flagged   = seg.get("flagged",  False)
            new_state = "translated" if approved else "needs-review"
            target_el.set("state", new_state)

            new_text = seg.get("target", "")
            if len(target_el) == 0:
                target_el.text = new_text
            else:
                target_el.text = new_text
                for child in target_el:
                    child.text = None
                    child.tail = None
            continue

        # ── Main path: update individual <mrk mtype="seg"> elements ──

        # Build mid → target mrk lookup for this TU
        tgt_mrk_map: dict[str, object] = {}
        if target_el is not None:
            for m in _seg_mrks(target_el):
                tgt_mrk_map[m.get("mid", "")] = m

        # Build mid → <sdl:seg> element lookup for conf updates
        seg_defs_el = tu.find(SEG_DEFS)
        sdl_seg_map: dict[str, object] = {}
        if seg_defs_el is not None:
            for sdl_seg in seg_defs_el.findall(SDL_SEG_TAG):
                sdl_seg_map[sdl_seg.get("id", "")] = sdl_seg

        for mid in [m.get("mid", "") for m in source_mrks]:
            seg = seg_map.get(f"{tu_id}:{mid}")
            if seg is None:
                continue

            approved = seg.get("approved", False)
            flagged  = seg.get("flagged",  False)
            new_conf = _approved_to_conf(approved, flagged)
            new_text = seg.get("target", "")

            # Update target <mrk mtype="seg" mid="N"> text
            tgt_mrk = tgt_mrk_map.get(mid)
            if tgt_mrk is not None:
                # Clear all children and tail text, set direct text
                tgt_mrk.text = new_text
                for child in list(tgt_mrk):
                    tgt_mrk.remove(child)

            # Update <sdl:seg conf="…"> — this is what Trados reads for status
            sdl_seg = sdl_seg_map.get(mid)
            if sdl_seg is not None:
                sdl_seg.set("conf", new_conf)

    # Write out, preserving the XML declaration and encoding
    tree.write(
        output_path,
        xml_declaration=True,
        encoding="utf-8",
        pretty_print=False,   # keep original whitespace intent
    )
