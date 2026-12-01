"""Pure projection of the bound model's new work into model version requests."""

from __future__ import unicode_literals

import json

from craydl_bridge import check


_ELEMENT_TOOL = "add_model_version_elements"
TOOLS = frozenset(
    (
        "job_model_versions",
        "start_model_version",
        _ELEMENT_TOOL,
        "complete_model_version",
    )
)
_REQUIRED_TOOLS = TOOLS | frozenset(("job_model_bindings",))

TEXT = {
    "start_refused": (
        "Craydl refused to start this send: the model's binding, phase or design option "
        "changed, or the model is marked survey only. Run Link Job, then send again. "
        "Nothing was sent."
    ),
    "start_uncertain": (
        "Craydl may have started a version. Run Send to Craydl again; "
        "an unfinished version is set aside when you send again."
    ),
    "elements_refused": (
        "Craydl did not take part {k} of {n} of this send. Run Send to Craydl again; "
        "the unfinished version is set aside when you send again."
    ),
    "elements_uncertain": (
        "Craydl may have taken part {k} of {n} of this send. Run Send to Craydl again; "
        "the unfinished version is set aside when you send again."
    ),
    "complete_refused": (
        "Craydl did not complete this send: the job's binding changed or a part is missing. "
        "Run Link Job if the model changed, then send again; "
        "the unfinished version is set aside when you send again."
    ),
    "complete_uncertain_done": "Craydl completed version {number}.",
    "complete_uncertain_not_done": "Craydl did not confirm this send. Run Send to Craydl again.",
    "complete_uncertain_unread": (
        "Craydl may have completed this send. If the job's model versions do not list it, send again."
    ),
    "too_many": (
        "This model has more {kind} in {phase} than one send takes ({limit}). Nothing was sent."
    ),
    "survey_only": (
        "This model is marked survey only, so there is nothing to send. "
        "Run Link Job to change that. Nothing was sent."
    ),
    "nothing_to_send": "Nothing in {phase} to send. Nothing was sent.",
    "no_tools": "This Craydl server does not accept models yet. Nothing was sent.",
    # The caller supplies a design-option line (including its leading newline) or "".
    "confirm": (
        "Send the model to {job}?\nPhase: {phase}{option}\n{counts}\n"
        "Craydl keeps this as a new version of the model. Nothing in the model changes."
    ),
    "sent": "Sent version {number} to {job}: {counts}.",
    "proposals": "Craydl offers {n} proposals to review on the job's Selections.",
    "unchanged": "Nothing in the model was changed.",
}

# Keep the wire field bounds and kinds aligned with RB4AB's element bodies.
_REQUIRED_TEXT = {
    "room": (("name", 255),),
    "item": (("category", 80), ("family", 255)),
    "material": (("name", 255),),
}
_ROOM_TEXT = (
    ("number", 30),
    ("level", 60),
    ("design_option", 255),
    ("stamp", 64),
)
_ITEM_TEXT = (
    ("type", 255),
    ("manufacturer", 255),
    ("model", 255),
    ("url", 1000),
    ("description", 500),
    ("room_key", 255),
    ("design_option", 255),
    ("stamp", 64),
    ("product_stamp", 64),
)
_MATERIAL_TEXT = (("material_class", 120), ("manufacturer", 255), ("model", 255))
_COUNTS = (
    ("rooms", "room_count", 2000),
    ("items", "item_count", 10000),
    ("materials", "material_count", 2000),
)
_MAX_ROWS = 100
_MAX_BYTES = 48000


def available(names):
    """Return whether discovery lists every tool needed by Send."""
    return _REQUIRED_TOOLS.issubset(names)


def _text(record, field):
    return record.get(field) or ""


def _cut(value, limit):
    if len(value) <= limit:
        return value
    cut = value[:limit]
    # IronPython can see UTF-16 pairs as two characters. Keep the pair intact.
    if 0xD800 <= ord(cut[-1]) <= 0xDBFF:
        return cut[:-1]
    return cut


def _row(kind, key, source, left_out):
    row = {"kind": kind, "key": key.strip()}
    limits = (("key", 255),) + _REQUIRED_TEXT[kind]
    for field, _ in _REQUIRED_TEXT[kind]:
        row[field] = _text(source, field).strip()
    if any(not row[field] for field, _ in limits):
        left_out["missing_name"] += 1
    elif any(len(row[field]) > limit for field, limit in limits):
        left_out["too_long"] += 1
    else:
        return row
    return None


def _optional_text(row, source, fields):
    for field, limit in fields:
        value = _cut(_text(source, field), limit)
        if value.strip():
            row[field] = value


def _copy_present(row, source, fields):
    for field in fields:
        value = source.get(field)
        if value is not None:
            row[field] = value


def _in_option(source, option):
    label = _text(source, "design_option")
    return not label or label == option


def _items(sources, phase, option, left_out):
    rows = []
    references = set()
    for source in sources:
        if not _in_option(source, option):
            continue
        # Check's classifiers take a validated snapshot. Normalize the fields
        # they index here without editing the source, even for a partial row.
        markers = {
            "created_phase": _text(source, "created_phase"),
            "demolished_phase": _text(source, "demolished_phase"),
            "nested": bool(source.get("nested")),
        }
        if not check.is_new(markers, phase):
            continue
        if check.is_nested_part(markers):
            left_out["nested_parts"] += 1
            continue
        # Wire fields matter only for product candidates. Blank category still
        # belongs to the missing-name counter in _row.
        category = _text(source, "category").strip()
        if category and category not in check.PRODUCT_CATEGORIES:
            left_out["non_product"] += 1
            continue
        row = _row("item", _text(source, "unique_id"), source, left_out)
        if row is None:
            continue
        room_key = _text(source, "room_unique_id").strip()
        # Keep the original reference for room inclusion; the wire field is bounded.
        if room_key:
            references.add(room_key)
        text = dict(source, stamp=source.get("selection_stamp"), room_key=room_key)
        _optional_text(row, text, _ITEM_TEXT)
        _copy_present(row, source, ("element_id", "in_place"))
        rows.append(row)
    return sorted(rows, key=lambda row: row["key"]), references


def _rooms(sources, phase, option, referenced, left_out):
    rows = {}
    for source in sources:
        key = _text(source, "unique_id").strip()
        if key not in referenced and not (
            _text(source, "phase") == phase and _in_option(source, option)
        ):
            continue
        if key in rows:
            continue
        row = _row("room", key, source, left_out)
        if row is not None:
            _optional_text(row, source, _ROOM_TEXT)
            _copy_present(row, source, ("element_id", "located", "area_sf"))
            rows[key] = row
    return [rows[key] for key in sorted(rows)]


def _materials(sources, phase, left_out):
    rows = {}
    # host_scan sorts by name stably. Keep that order for metadata precedence.
    for source in sources:
        count = (source.get("uses") or {}).get(phase) or 0
        if count < 1:
            continue
        key = _text(source, "name").strip()
        row = rows.get(key)
        if row is None:
            row = _row("material", key, source, left_out)
            if row is None:
                continue
            row["uses"] = 0
            rows[key] = row
        row["uses"] += count
        _optional_text(
            row,
            source,
            ((field, limit) for field, limit in _MATERIAL_TEXT if field not in row),
        )
    return [rows[key] for key in sorted(rows)]


def elements(snapshot, bound):
    """Return the ordered element rows to send and counts of skipped candidates."""
    if bound.get("survey_only"):
        raise ValueError("survey_only")
    binding_id = _text(bound, "id")
    if not binding_id or _text(snapshot.get("model") or {}, "binding_id") != binding_id:
        raise ValueError("other_model")
    phase = _text(bound, "phase").strip()
    option = _text(bound, "design_option")
    left_out = dict(nested_parts=0, non_product=0, too_long=0, missing_name=0)
    items, references = _items(snapshot.get("items") or (), phase, option, left_out)
    return {
        "rooms": _rooms(
            snapshot.get("rooms") or (), phase, option, references, left_out
        ),
        "items": items,
        "materials": _materials(
            (snapshot.get("materials") or {}).get("used") or (), phase, left_out
        ),
        "left_out": left_out,
    }


def summary(found):
    """Return confirmation counts and a stable list of family/type groups."""
    room_keys = set(row["key"] for row in found["rooms"])
    groups = {}
    outside = 0
    for row in found["items"]:
        pair = (row["family"], _text(row, "type"))
        groups[pair] = groups.get(pair, 0) + 1
        if row.get("room_key") not in room_keys:
            outside += 1
    return {
        "rooms": len(found["rooms"]),
        "items": len(found["items"]),
        "outside_rooms": outside,
        "item_groups": [
            dict(family=family, type=type_name, count=groups[(family, type_name)])
            for family, type_name in sorted(groups)
        ],
        "materials": len(found["materials"]),
        "left_out": dict(found["left_out"]),
    }


def start_args(snapshot, bound, job_id, found):
    """Check per-kind limits and build the version header before any call."""
    phase = _text(bound, "phase").strip()
    args = dict(
        job_id=job_id,
        binding_id=_text(bound, "id"),
        phase=phase,
        schema=_text(snapshot, "schema"),
        extension_version=_text(snapshot, "extension_version"),
        taken_at=_text(snapshot, "taken_at"),
        model_title=_cut(_text(snapshot.get("model") or {}, "title"), 255),
    )
    option = _text(bound, "design_option")
    if option:
        args["design_option"] = option
    for kind, field, limit in _COUNTS:
        count = len(found[kind])
        if count > limit:
            raise ValueError(
                TEXT["too_many"].format(kind=kind, phase=phase, limit=limit)
            )
        args[field] = count
    return args


def element_args(job_id, version_id, found):
    """Pack complete rows into calls, using the same ASCII JSON as the client."""
    args = dict(job_id=job_id, version_id=version_id, elements=[])
    envelope = len(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 999999999,
                "method": "tools/call",
                "params": {"name": _ELEMENT_TOOL, "arguments": args},
            }
        )
    )
    calls = []
    rows = []
    size = envelope
    for kind, _, _limit in _COUNTS:
        for row in found[kind]:
            # The empty envelope already includes the list brackets. Default
            # json.dumps separates adjacent rows with exactly two ASCII bytes.
            row_size = len(json.dumps(row))
            if envelope + row_size > _MAX_BYTES:
                raise ValueError("One model element exceeds the request size limit.")
            if (
                len(rows) == _MAX_ROWS
                or size + row_size + (2 if rows else 0) > _MAX_BYTES
            ):
                calls.append(dict(args, elements=rows))
                rows = []
                size = envelope
            size += row_size + (2 if rows else 0)
            rows.append(row)
    if rows:
        calls.append(dict(args, elements=rows))
    return calls


def refusal(stage, error, k=None, n=None):
    """Explain a stopped call. For uncertain completion, default to no readback.

    A caller that reads the version uses complete_uncertain_done or
    complete_uncertain_not_done instead when the result is known.
    """
    if error.code == "uncertain":
        key = (
            "complete_uncertain_unread" if stage == "complete" else stage + "_uncertain"
        )
        return TEXT[key].format(k=k, n=n)
    # Use the exception argument directly: str(error) can lose Unicode in Py2.
    message = error.args[0]
    if error.code == "tool_error":
        try:
            payload = json.loads(message)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            if payload.get("code") == "conflict":
                return TEXT[stage + "_refused"].format(k=k, n=n)
            if isinstance(payload.get("message"), (str, type(""))):
                message = payload["message"]
    return message + " Nothing more was sent."
