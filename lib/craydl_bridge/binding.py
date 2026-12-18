"""Pure rules for recognizing a Revit model and planning a binding write."""

from __future__ import unicode_literals


TOOLS = frozenset(("job_model_bindings", "bind_job_model", "update_job_model_binding"))

TEXT = {
    "bound": "This is the model bound to the job in Craydl.",
    "bound_survey": "This is the model bound to the job in Craydl, marked survey only.",
    "other_model": "This job is bound to {model_title} (confirmed {confirmed_at}).",
    "not_bound": "This job does not have a model binding in Craydl.",
    "unavailable": "This Craydl server does not record model bindings; only the model is linked.",
}

_CLOUD_FIELDS = ("cloud_project_guid", "cloud_model_guid")


def available(names):
    """The server must list the complete binding tool set."""
    return TOOLS.issubset(names)


def active(records):
    """Return the only active record, refusing an inconsistent history."""
    current = None
    for record in records:
        if not record.get("replaced_at"):
            if current is not None:
                raise ValueError("Craydl returned more than one active model binding.")
            current = record
    return current


def _guid(value):
    return (value or "").lower()


def state(records, stamp, identity):
    record = active(records)
    if record is None:
        return {"state": "not_bound", "binding": None}
    binding_id = _guid(record.get("id"))
    bound_model = _guid(record.get("cloud_model_guid"))
    open_model = _guid(identity.get("cloud_model_guid"))
    # A binding recorded in Forma has not been stamped into Revit yet.
    if not stamp and binding_id and bound_model and bound_model == open_model:
        return {"state": "bound", "binding": record, "needs_stamp": True}
    stamp_matches = binding_id and binding_id == _guid(stamp)
    cloud_differs = bound_model and open_model and bound_model != open_model
    return {
        "state": "bound" if stamp_matches and not cloud_differs else "other_model",
        "binding": record,
    }


def default_phase(found, phases):
    if found["state"] == "bound":
        phase = found["binding"].get("phase") or ""
        if phase in phases:
            return phase
    return phases[-1]


def default_option(found, options):
    if found["state"] == "bound":
        option = found["binding"].get("design_option") or ""
        if option in options:
            return option
    return ""


def write_request(found, job_id, current_job_id, choice, identity):
    """Return a create/update plan for the chosen model, or None for a no-op."""
    title = identity.get("title") or ""
    phase = choice.get("phase") or ""
    option = choice.get("design_option") or ""
    survey_only = bool(choice.get("survey_only"))
    for field, value, limit in (
        ("model_title", title, 255),
        ("phase", phase, 120),
        ("design_option", option, 255),
    ):
        if len(value) > limit:
            raise ValueError("%s must be at most %d characters." % (field, limit))

    # Revit reads these together, and the server only accepts the pair.
    cloud = {}
    if all(identity.get(field) for field in _CLOUD_FIELDS):
        cloud = {field: identity[field] for field in _CLOUD_FIELDS}

    needs_stamp = found.get("needs_stamp")
    if found["state"] == "bound" and (
        needs_stamp or _guid(job_id) == _guid(current_job_id)
    ):
        record = found["binding"]
        changes = {}
        if phase != (record.get("phase") or ""):
            changes["phase"] = phase
        if survey_only != bool(record.get("survey_only")):
            changes["survey_only"] = survey_only
        if option != (record.get("design_option") or ""):
            changes["design_option"] = option
        if not any(record.get(field) for field in _CLOUD_FIELDS):
            changes.update(cloud)
        # A no-op can exit Link Job before it writes the missing stamp.
        if not changes and not needs_stamp:
            return None
        return "update", dict(
            changes, job_id=job_id, binding_id=record.get("id"), model_title=title
        )

    args = dict(job_id=job_id, model_title=title, phase=phase, survey_only=survey_only)
    if option:
        args["design_option"] = option
    args.update(cloud)
    return "create", args
