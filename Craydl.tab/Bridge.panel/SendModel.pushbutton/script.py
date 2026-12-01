"""Confirm and send a bound model's new work without editing the model."""

from __future__ import unicode_literals

from pyrevit import forms, revit

from craydl_bridge import binding, check, host, host_scan, params, send
from craydl_bridge.client import CraydlError

TITLE = "Send to Craydl"
JOB_GUID = params.PARAMETERS[0]["guid"]
BINDING_GUID = params.PARAMETERS[4]["guid"]
NOT_SENT = "Nothing was sent."
LINK_AGAIN = (
    "Run Link Job to confirm this model and the phase that holds the new work. "
    + NOT_SENT
)


def alert(text, **options):
    return forms.alert(text, title=TITLE, **options)


def binding_stop(state, record):
    alert(binding.TEXT[state].format(**(record or {})) + "\n" + LINK_AGAIN)


def counted(count, singular, plural):
    return "%s %s" % (count, singular if count == 1 else plural)


def count_line(counts):
    return ", ".join(
        (
            counted(counts["rooms"], "room", "rooms"),
            counted(counts["items"], "item", "items"),
            "%s outside any room" % counts["outside_rooms"],
            counted(counts["materials"], "material", "materials"),
        )
    )


def confirmation_counts(counts):
    lines = [count_line(counts)]
    if counts["item_groups"]:
        lines.append("Items by family and type:")
        for group in counts["item_groups"]:
            label = group["family"]
            if group["type"]:
                label += " / " + group["type"]
            lines.append("%s %s" % (group["count"], label))
    omitted = counts["left_out"]
    lines.append(
        "Left out: %s, %s, %s too long, %s missing a name or ID."
        % (
            counted(omitted["nested_parts"], "nested part", "nested parts"),
            counted(omitted["non_product"], "non-product item", "non-product items"),
            omitted["too_long"],
            omitted["missing_name"],
        )
    )
    return "\n".join(lines)


def reply_data(reply):
    data = reply.get("data") if isinstance(reply, dict) else None
    return data if isinstance(data, dict) else {}


def integer(value):
    # bool is not a count; JSON integers can also be long under IronPython 2.
    return isinstance(value, (int, type(1 << 64))) and not isinstance(value, bool)


def report_completion(client, version_args):
    try:
        records = client.read_all(
            "job_model_versions", {"job_id": version_args["job_id"]}
        )
        for record in records:
            if (
                record.get("id") == version_args["version_id"]
                and record.get("state") == "complete"
            ):
                number = record.get("number")
                if not integer(number):
                    raise ValueError("Invalid model version number.")
                alert(send.TEXT["complete_uncertain_done"].format(number=number))
                return
    except Exception:
        alert(send.TEXT["complete_uncertain_unread"])
        return
    alert(send.TEXT["complete_uncertain_not_done"])


def send_version(client, start, found, counts, job_name):
    try:
        data = reply_data(client.write("start_model_version", start))
        version_id = data.get("id")
        if not params.is_job_id(version_id):
            raise CraydlError("uncertain", "Invalid model version id.")
    except CraydlError as error:
        alert(send.refusal("start", error))
        return

    version_args = {"job_id": start["job_id"], "version_id": version_id}
    try:
        batches = send.element_args(start["job_id"], version_id, found)
    except ValueError as error:
        alert("%s Nothing more was sent." % error)
        return
    for index, args in enumerate(batches, 1):
        try:
            client.write("add_model_version_elements", args)
        except CraydlError as error:
            alert(send.refusal("elements", error, k=index, n=len(batches)))
            return

    try:
        data = reply_data(client.write("complete_model_version", version_args))
        number = data.get("number")
        if not integer(number):
            raise CraydlError("uncertain", "Invalid model version number.")
    except CraydlError as error:
        if error.code == "uncertain":
            report_completion(client, version_args)
        else:
            alert(send.refusal("complete", error))
        return

    lines = [
        send.TEXT["sent"].format(number=number, job=job_name, counts=count_line(counts))
    ]
    proposals = data.get("open_proposals")
    if integer(proposals):
        lines.append(send.TEXT["proposals"].format(n=proposals))
    lines.append(send.TEXT["unchanged"])
    alert("\n".join(lines))


def main():
    doc = revit.doc
    try:
        host.require_project(doc)
    except Exception as error:
        alert("%s\n%s" % (error, NOT_SENT))
        return
    try:
        client = host.connected_client()
    except Exception:
        alert("Could not read the connection. Run Connect first. " + NOT_SENT)
        return
    if client is None:
        alert("Run Connect first. " + NOT_SENT)
        return
    try:
        job_id = host.read_stamp(doc.ProjectInformation, JOB_GUID)
    except Exception as error:
        alert("%s\nRun Link Job first. %s" % (error, NOT_SENT))
        return
    if not params.is_job_id(job_id):
        alert("Run Link Job first. " + NOT_SENT)
        return

    args = {"job_id": job_id}
    try:
        job = reply_data(client.call_tool("job_lookup", args))
        if job.get("id") != job_id:
            raise ValueError("Invalid current-job reply.")
        if not send.available(client.list_tools()):
            alert(send.TEXT["no_tools"])
            return
        records = client.read_all("job_model_bindings", args)
        stamp = host.read_stamp(doc.ProjectInformation, BINDING_GUID)
        current = binding.state(records, stamp, host.model_identity(doc))
    except Exception as error:
        alert("Could not read the job or its binding: %s\n%s" % (error, NOT_SENT))
        return
    bound = current["binding"]
    if current["state"] != "bound":
        binding_stop(current["state"], bound)
        return
    if bound.get("survey_only"):
        alert(send.TEXT["survey_only"])
        return

    try:
        snapshot = host_scan.read_snapshot(doc, host_scan.utc_now())
        problems = check.validate(snapshot)
        if problems:
            alert(
                "Snapshot could not be checked:\n%s\n%s"
                % ("\n".join(problems), NOT_SENT)
            )
            return
    except Exception as error:
        alert("%s\n%s" % (error, NOT_SENT))
        return
    try:
        found = send.elements(snapshot, bound)
        counts = send.summary(found)
    except ValueError as error:
        if error.args == ("other_model",):
            binding_stop("other_model", bound)
        else:
            alert("%s\n%s" % (error, NOT_SENT))
        return
    try:
        start = send.start_args(snapshot, bound, job_id, found)
    except ValueError as error:
        alert(error.args[0])  # Already person-facing, including "Nothing was sent."
        return
    phase = start["phase"]
    if not (counts["rooms"] or counts["items"] or counts["materials"]):
        alert(send.TEXT["nothing_to_send"].format(phase=phase))
        return
    option = start.get("design_option")
    job_name = job.get("name") or job_id
    if alert(
        send.TEXT["confirm"].format(
            job=job_name,
            phase=phase,
            option="\nDesign option: %s" % option if option else "",
            counts=confirmation_counts(counts),
        ),
        yes=True,
        no=True,
    ):
        send_version(client, start, found, counts, job_name)


main()
