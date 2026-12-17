"""Ask Forma to publish the last synchronized state of the bound cloud model."""

from __future__ import unicode_literals

from pyrevit import forms, revit

from craydl_bridge import binding, host, host_export, host_publish, params, publish
from craydl_bridge.client import CraydlError

TITLE = "Publish to Forma"
TEXT = publish.TEXT
JOB_GUID = params.PARAMETERS[0]["guid"]
BINDING_GUID = params.PARAMETERS[4]["guid"]


def alert(text, **options):
    return forms.alert(text, title=TITLE, **options)


def stopped(line):
    alert(line + " Nothing was published.")


def reply_data(reply):
    data = reply.get("data") if isinstance(reply, dict) else None
    return data if isinstance(data, dict) else {}


def confirmation(model, job, settings, view):
    number = view.get("latest_version_number")
    latest = "none yet"
    if number is not None:
        latest = "version %s (%s)" % (
            number,
            publish.when(view.get("latest_version_at")),
        )
    return TEXT["confirm"].format(
        model=model,
        job=job,
        settings=settings,
        latest=latest,
        requested=publish.when(view.get("publish_requested_at")),
        synced=publish.when(view.get("synced_at")),
    )


def main():
    doc = revit.doc
    try:
        host.require_project(doc)
        if not host_publish.is_cloud_model(doc):
            return stopped(TEXT["not_cloud"])
        if not host_export.is_workshared(doc):
            return stopped(TEXT["not_workshared"])
    except Exception as error:
        return stopped("%s" % error)

    try:
        client = host.connected_client()
    except Exception:
        return stopped("Could not read the connection. Run Connect first.")
    if client is None:
        return stopped("Run Connect first.")
    try:
        job_id = host.read_stamp(doc.ProjectInformation, JOB_GUID)
    except Exception:
        return stopped(TEXT["link_job"])
    if not params.is_job_id(job_id):
        return stopped(TEXT["link_job"])

    args = {"job_id": job_id}
    try:
        job = reply_data(client.call_tool("job_lookup", args))
        if job.get("id") != job_id:
            raise ValueError("Invalid current-job reply.")
        if not publish.available(client.list_tools()):
            return stopped(TEXT["no_tools"])
        records = client.read_all("job_model_bindings", args)
        stamp = host.read_stamp(doc.ProjectInformation, BINDING_GUID)
        identity = host.model_identity(doc)
        found = binding.state(records, stamp, identity)
        view = reply_data(client.call_tool("job_forma_model", args))
        reason = publish.stop(found, identity, view)
        if reason:
            source, key = reason
            if source == "binding":
                line = binding.TEXT[key].format(**(found["binding"] or {}))
                return stopped(line + "\n" + TEXT["link_job"])
            return stopped(TEXT[key])
        if host_export.has_unsaved_changes(doc):
            return stopped(TEXT["unsaved"])
        settings = publish.settings_line(host_publish.publish_settings(doc))
        prompt = confirmation(identity["title"], job["name"], settings, view)
    except Exception as error:
        return stopped(
            "Could not read the job, its binding or its Forma model: %s" % error
        )

    if not alert(prompt, yes=True, no=True):
        return
    try:
        client.write("publish_job_forma_model", args)
    except CraydlError as error:
        kind, line = publish.refusal(error)
        if kind == "uncertain":
            alert(line)
        else:
            stopped(line)
        return
    alert(TEXT["started"])


main()
