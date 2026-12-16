"""Host-independent drawing list, export and upload rules for Export Drawings."""

from __future__ import unicode_literals

import json
import re

from craydl_bridge import binding, params

JOB_GUID = params.PARAMETERS[0]["guid"]
BINDING_GUID = params.PARAMETERS[4]["guid"]
_ENTRY_TOOL = "add_drawing_list_entries"
TOOLS = frozenset(
    (
        "start_drawing_list",
        _ENTRY_TOOL,
        "complete_drawing_list",
        "job_drawing_exports",
        "drawing_export_items",
        "claim_drawing_export",
        "add_drawing_export_uploads",
        "complete_drawing_export",
    )
)
_REQUIRED_TOOLS = TOOLS | frozenset(("job_model_bindings", "job_lookup"))

PRESET_ID = "studio-1"
DWG_SETUP_NAME = ""
DWG_DEFAULT_NOTE = "dwg_default_options"
PRESET = {
    "pdf": {
        "paper": "sheet",
        "placement": "center",
        "vector": True,
        "color": "color",
        "hide_crop": True,
        "hide_scope": True,
        "hide_reference_planes": True,
    },
    "dwg": {"setup": DWG_SETUP_NAME, "merged_views": True, "coordinates": "shared"},
}
CONTENT_TYPES = {"pdf": "application/pdf", "dwg": "image/vnd.dwg"}
MAX_FILE_BYTES = 100 * 1024 * 1024
UPLOADS_PER_CALL = 5
BATCH_BYTES = 25 * 1024 * 1024
MAX_ITEMS = 100
EXPORTABLE_VIEW_TYPES = frozenset(
    (
        "FloorPlan",
        "CeilingPlan",
        "Elevation",
        "Section",
        "Detail",
        "DraftingView",
        "ThreeD",
        "AreaPlan",
        "EngineeringPlan",
    )
)
_MAX_ROWS = 100
_MAX_BYTES = 48000
_TEXT_TYPES = (str, type(""))
_BAD_FILE_CHARS = re.compile('[\\\\/:*?"<>|\x00-\x1f\x7f-\x9f]')

TEXT = {
    "no_tools": "This Craydl server does not support Export Drawings yet. Nothing was sent.",
    "old_revit": "Export Drawings needs Revit 2022 or later. Nothing was sent.",
    "connect": "Run Connect first. Nothing was sent.",
    "link": "Run Link Job first. Nothing was sent.",
    "unsaved": "Save the model first. Nothing was sent.",
    "unsaved_workshared": "Save and sync with central first. Nothing was sent.",
    "too_many": "This model has more than {limit} {kind}. Nothing was sent.",
    "confirm": (
        "Send the list of {sheets} sheets and {views} views to {job} and export "
        "the requested drawings?\n{requests}\n\nThe files show this session. "
        "Sync first to include others' work. Revit will be busy while it exports. "
        "Nothing in the model changes."
    ),
    "request": "{who} requested {pdf} PDF and {dwg} DWG files on {when}.",
    "list_start_refused": (
        "Craydl did not start the drawing list. Check the model with Link Job. Nothing was sent."
    ),
    "list_start_uncertain": (
        "Craydl may have started the drawing list. Run Export Drawings again to replace it."
    ),
    "list_entries_refused": (
        "Craydl refused part {k} of {n} of the drawing list. Run Export Drawings again."
    ),
    "list_entries_uncertain": (
        "Craydl may have received part {k} of {n} of the drawing list. Run Export Drawings again."
    ),
    "list_complete_refused": (
        "Craydl did not complete the drawing list. Check the model with Link Job, then try again."
    ),
    "list_complete_uncertain": (
        "Craydl may have completed the drawing list. Check the job's Drawings before trying again."
    ),
    "list_sent": "Sent the list of {sheets} sheets and {views} views to {job}.",
    "nothing_waiting": "No drawing requests are waiting.",
    "skipped_preset": "Skipped this request because it needs a different export preset.",
    "skipped_binding": "Skipped this request because it was made for another model.",
    "claim_refused": (
        "Craydl did not start this request: another person may be exporting it, "
        "it was cancelled, or it was made for another model. Nothing was exported for it."
    ),
    "claim_uncertain": (
        "Craydl may have started this request. Nothing was exported for it. Check the job's Drawings."
    ),
    "uploads_refused": "Craydl refused upload links for this batch. Its files were not sent.",
    "uploads_uncertain": (
        "Craydl did not confirm the upload links. Nothing more was sent for this request. "
        "Check the job's Drawings."
    ),
    "complete_refused": (
        "Craydl refused the export report. Check the job's Drawings before requesting files again."
    ),
    "complete_uncertain": (
        "Craydl may have received the export report. Check the job's Drawings before trying again."
    ),
    "request_done": "{n} of {m} files sent; Craydl is putting them in the job's Drive folder.",
    "request_partial": (
        "{n} of {m} files sent; Craydl is putting them in the job's Drive folder.\n{failures}"
    ),
    "request_failed": "0 of {m} files sent.\n{failures}",
    "failure": "{name}: {reason}",
    "summary": "{results}\nNothing in the model was changed.",
}


def available(names):
    return _REQUIRED_TOOLS.issubset(names)


def binding_stop(current):
    line = binding.TEXT[current["state"]].format(**(current["binding"] or {}))
    return line + "\n" + TEXT["link"]


def paper_text(width_ft, height_ft):
    if width_ft is None or height_ft is None:
        return None
    return "%.2f x %.2f in" % (width_ft * 12, height_ft * 12)


def _cut(value, limit):
    # IronPython may count a UTF-16 surrogate pair as two characters.
    cut = value[:limit]
    if cut and 0xD800 <= ord(cut[-1]) <= 0xDBFF:
        return cut[:-1]
    return cut


def entries(found):
    """Project read_drawings' sheets and views; carry the active binding for plan."""
    left_out = dict(missing_name=0, too_long=0)
    model = dict(
        binding_id=found.get("binding_id"), sheets=[], views=[], left_out=left_out
    )
    for kind in ("sheet", "view"):
        for source in found.get(kind + "s", ()):
            if kind == "sheet":
                if source.get("placeholder"):
                    continue
            elif (
                source.get("template")
                or source.get("view_type") not in EXPORTABLE_VIEW_TYPES
            ):
                continue
            key = (source.get("unique_id") or "").strip()
            name = (source.get("name") or "").strip()
            number = (source.get("number") or "").strip() if kind == "sheet" else None
            if not key or not name or (kind == "sheet" and not number):
                left_out["missing_name"] += 1
                continue
            if len(key) > 255 or len(name) > 255 or (number and len(number) > 60):
                left_out["too_long"] += 1
                continue
            row = dict(
                kind=kind,
                key=key,
                name=name,
                element_id=source["element_id"],
                printable=source["printable"],
            )
            if kind == "sheet":
                row["number"] = number
                for field in ("paper", "revision"):
                    if source.get(field):
                        row[field] = _cut(source[field], 60)
            else:
                row["view_type"] = source["view_type"]
            model[kind + "s"].append(row)
    return model


def list_start_args(
    job_id, binding_id, revit_version, extension_version, model_title, found
):
    """Validate the projected counts before the first write."""
    for kind, limit in (("sheets", 2000), ("views", 5000)):
        if len(found[kind]) > limit:
            raise ValueError(TEXT["too_many"].format(kind=kind, limit=limit))
    return dict(
        job_id=job_id,
        binding_id=binding_id,
        revit_version=revit_version,
        extension_version=extension_version,
        model_title=_cut(model_title, 255),
        sheet_count=len(found["sheets"]),
        view_count=len(found["views"]),
    )


def entry_args(job_id, list_id, found):
    """Count the full ASCII JSON-RPC envelope and whole rows as in send.element_args."""
    args = dict(job_id=job_id, drawing_list_id=list_id, entries=[])
    envelope = len(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 999999999,
                "method": "tools/call",
                "params": {"name": _ENTRY_TOOL, "arguments": args},
            }
        )
    )
    calls = []
    rows = []
    size = envelope
    for row in found["sheets"] + found["views"]:
        row_size = len(json.dumps(row))
        if envelope + row_size > _MAX_BYTES:
            raise ValueError("One drawing exceeds the request size limit.")
        # The envelope already contains []; adjacent rows add a comma and space.
        if len(rows) == _MAX_ROWS or size + row_size + (2 if rows else 0) > _MAX_BYTES:
            calls.append(dict(args, entries=rows))
            rows = []
            size = envelope
        size += row_size + (2 if rows else 0)
        rows.append(row)
    if rows:
        calls.append(dict(args, entries=rows))
    return calls


def file_name(item, fmt, used):
    """Reserve a case-insensitive file name in this request's set."""
    stem = item["name"]
    if item["kind"] == "sheet":
        stem = item["number"] + " - " + stem
    stem = _BAD_FILE_CHARS.sub("-", stem)
    index = 1
    while True:
        suffix = "" if index == 1 else " (%d)" % index
        base = _cut(stem, 150 - len(suffix)).rstrip() or "-"
        name = base + suffix + "." + fmt
        if name.lower() not in used:
            used.add(name.lower())
            return name
        index += 1


def plan(request, items, model):
    """Resolve requested keys against entries(), never against stale element ids."""
    if request.get("preset") != PRESET_ID:
        return {"skip": "preset"}
    # Like binding.state, accept either case in the model stamp.
    stamp = model.get("binding_id")
    if not stamp or (request.get("binding_id") or "").lower() != stamp.lower():
        return {"skip": "other_binding"}
    current = {
        (row["kind"], row["key"]): row for row in model["sheets"] + model["views"]
    }
    used = set()
    exports, failed = [], []
    for item in items:
        row = current.get((item["kind"], item["key"]))
        item_id = item["item_id"]
        fmt = item["format"]
        if row is None:
            failed.append(dict(item_id=item_id, reason="not_in_model"))
        elif fmt == "pdf" and not row["printable"]:
            failed.append(dict(item_id=item_id, reason="not_printable"))
        else:
            exports.append(
                dict(
                    item_id=item_id,
                    element_id=row["element_id"],
                    format=fmt,
                    file_name=file_name(item, fmt, used),
                )
            )
    return dict(exports=exports, failed=failed)


def upload_row(export, size_bytes, note=None):
    """Only send wire fields. An absent or missing DWG setup uses Revit defaults."""
    row = dict(
        item_id=export["item_id"], file_name=export["file_name"], size_bytes=size_bytes
    )
    if export["format"] == "dwg" and (not DWG_SETUP_NAME or note == DWG_DEFAULT_NOTE):
        row["export_note"] = DWG_DEFAULT_NOTE
    return row


def batches(done):
    """Return (upload batches, failures) in export order, allowing a large singleton."""
    groups, failed = [], []
    group = []
    total = 0
    for row in done:
        size = row["size_bytes"]
        # One empty export would cause the server to reject the entire batch.
        if size < 1:
            failed.append(dict(item_id=row["item_id"], reason="export_failed"))
            continue
        if size > MAX_FILE_BYTES:
            failed.append(dict(item_id=row["item_id"], reason="too_large"))
            continue
        if group and (len(group) == UPLOADS_PER_CALL or total + size > BATCH_BYTES):
            groups.append(group)
            group = []
            total = 0
        group.append(row)
        total += size
    if group:
        groups.append(group)
    return groups, failed


def upload_urls(reply, expected_ids):
    """Index links by item, not position. Pass the batch's ids before any PUT.

    The server returns only the links, not a separate copy of the requested ids.
    """
    error = TEXT["uploads_uncertain"]
    if not isinstance(reply, dict) or reply.get("truncated"):
        raise ValueError(error)
    data = reply.get("data")
    rows = data.get("upload_urls") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError(error)
    links = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(error)
        item_id, url = row.get("item_id"), row.get("url")
        if not all(isinstance(s, _TEXT_TYPES) and s.strip() for s in (item_id, url)):
            raise ValueError(error)
        if item_id in links:
            raise ValueError(error)
        links[item_id] = url
    if set(links) != set(expected_ids):
        raise ValueError(error)
    return links


def refusal(stage, error, k=None, n=None):
    """Render the dispatcher's conflict envelope or the client's uncertain outcome."""
    if error.code == "uncertain":
        return TEXT[stage + "_uncertain"].format(k=k, n=n)
    message = error.args[0]  # str(error) can lose Unicode in Python 2.
    if error.code == "tool_error":
        try:
            payload = json.loads(message)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            if payload.get("code") == "conflict":
                return TEXT[stage + "_refused"].format(k=k, n=n)
            for field in ("message", "code"):
                value = payload.get(field)
                if isinstance(value, _TEXT_TYPES) and value.strip():
                    message = value
                    break
    return message + " Nothing more was sent."
