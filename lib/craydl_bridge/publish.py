"""Pure checks and messages for publishing the open cloud model to Forma."""

from __future__ import unicode_literals

import json

from craydl_bridge import binding

TOOLS = frozenset(
    ("job_lookup", "job_model_bindings", "job_forma_model", "publish_job_forma_model")
)
VIEW_FIELDS = frozenset(
    (
        "state",
        "connection_state",
        "latest_version_number",
        "latest_version_at",
        "synced_at",
        "publish_requested_at",
    )
)

TEXT = {
    "not_cloud": "Publish to Forma works on cloud models only.",
    "not_workshared": (
        "This cloud model is not workshared; it publishes to Forma each time you save it."
    ),
    "link_job": "Run Link Job first.",
    "no_tools": "This Craydl server cannot publish to Forma yet.",
    "no_cloud_ids": "Run Link Job on this cloud model so Craydl records its cloud ids.",
    "other_cloud_model": (
        "Craydl has a different cloud model bound to this job. Run Link Job on this "
        "model; Craydl then finds it in Forma within a few minutes."
    ),
    "not_connected": (
        "This company has no Autodesk connection in Craydl. Ask a company admin to "
        "connect Autodesk in Settings \u2192 Integrations."
    ),
    "choose_account": (
        "Ask a company admin to choose the Forma account in Settings \u2192 Integrations."
    ),
    "needs_reconnect": (
        "Craydl's Autodesk sign-in needs renewing. Ask a company admin to sign in to "
        "Autodesk again in Settings \u2192 Integrations."
    ),
    "not_linked": (
        "Craydl has not found this model in Forma yet. A PM or admin can pick it on "
        "the job's Forma model screen, or a company admin can press Scan now in "
        "Settings \u2192 Integrations."
    ),
    "unsaved": "Save and sync with central first.",
    "not_allowed": "Only a PM, admin or studio user can publish.",
    "publish_refused": "Forma refused the publish.",
    "no_sheets": (
        "No sheet is ticked in Publish Settings, so Forma will publish no drawings. "
        "To change that, open Collaborate \u2192 Publish Settings, tick the sheet set, "
        "and synchronize."
    ),
    "settings_unknown": (
        "Could not read Publish Settings; check that the sheets you need are ticked."
    ),
    "confirm": (
        "Publish {model} to Forma for {job}?\n{settings}\n"
        "Latest version in Forma: {latest}.\n"
        "Last publish Craydl asked for: {requested}.\n"
        "Forma publishes the last synchronized state. Last sync Craydl heard of: {synced}.\n"
        "Nothing in the model changes."
    ),
    "started": (
        "Publishing started; the new version is usually ready in a few minutes. "
        "Click Publish to Forma again, or open the job's Forma model screen in "
        "Craydl, to see it."
    ),
    "uncertain": (
        "Craydl may have asked Forma to publish. Click Publish to Forma again in a few "
        "minutes to check before publishing again."
    ),
}


def available(names):
    return TOOLS.issubset(names)


def when(text):
    """Shorten only recognizable UTC times; keep unfamiliar server values intact."""
    if not text:
        return "none"
    if (
        len(text) > 16
        and text.endswith(("Z", "+00:00"))
        and text[4] == text[7] == "-"
        and text[10] in ("T", " ")
        and text[13] == ":"
        and (text[:4] + text[5:7] + text[8:10] + text[11:13] + text[14:16]).isdigit()
    ):
        return text[:16].replace("T", " ") + " UTC"
    return text


def stop(found, identity, view):
    """Return the first reason to stop, with its message table and key."""
    if found["state"] != "bound":
        return "binding", found["state"]
    record = found["binding"]
    if not all(record.get(field) for field in binding._CLOUD_FIELDS):
        return "text", "no_cloud_ids"
    for field in binding._CLOUD_FIELDS:
        if binding._guid(record[field]) != binding._guid(identity.get(field)):
            return "text", "other_cloud_model"

    connection = view["connection_state"]
    if connection in ("none", "disconnected"):
        return "text", "not_connected"
    if connection == "choose_account":
        return "text", "choose_account"
    if connection == "needs_reauth":
        return "text", "needs_reconnect"
    if view["state"] != "linked":
        return "text", "not_linked"
    return None


def settings_line(summary):
    if summary["state"] == "none":
        return TEXT["no_sheets"]
    if summary["state"] != "read":
        return TEXT["settings_unknown"]
    sets = summary["sets"]
    sheets = views = 0
    for item in sets:
        for count in (item["sheets"], item["views"]):
            if isinstance(count, bool) or not isinstance(count, (int, type(1 << 64))):
                return TEXT["settings_unknown"]
        sheets += item["sheets"]
        views += item["views"]
    if not sheets:
        return TEXT["no_sheets"]
    names = ", ".join(item["name"] for item in sets)
    return "Publish Settings: {0} sheets and {1} views in {2}.".format(
        sheets, views, names
    )


def refusal(error):
    if error.code == "uncertain":
        return "uncertain", TEXT["uncertain"]
    text = error.args[0]  # Keep Unicode intact on IronPython 2.
    if error.code != "tool_error":
        return "other", text
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return "other", text
    if not isinstance(payload, dict):
        return "other", text
    code = payload.get("code")
    if code == "permission_denied":
        return "not_allowed", TEXT["not_allowed"]
    message = payload.get("message")
    if not isinstance(message, (type(""), str)):
        message = None
    if code == "conflict":
        return "conflict", message or TEXT["publish_refused"]
    return "other", message or text
