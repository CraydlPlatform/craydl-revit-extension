"""Choose a Craydl job and stamp Project Information, after confirmation only."""

from __future__ import unicode_literals

from pyrevit import forms, revit

from craydl_bridge import binding, host, params
from craydl_bridge.client import CraydlError

TITLE = "Craydl Link Job"
JOB_GUID = params.PARAMETERS[0]["guid"]
BINDING_GUID = params.PARAMETERS[4]["guid"]
MAIN_MODEL = "Main model"
NEW_WORK = "New work"
SURVEY = "A survey only, nothing designed yet"


def summary(job):
    return "Name: %s\nCustomer: %s\nLocation: %s\nStatus: %s" % (
        job.get("name") or "(unnamed)",
        job.get("customer_name") or "(not provided)",
        job.get("location") or "(not provided)",
        job.get("status") or "(not provided)",
    )


def ask_binding(doc, found):
    phases = host.phase_names(doc)
    if not phases:
        raise ValueError("This model has no phases.")
    phase = forms.ask_for_one_item(
        phases,
        default=binding.default_phase(found, phases),
        prompt="Which phase holds the new work? For a survey or as-built model, "
        "choose the phase it is drawn in.",
        title=TITLE,
    )
    if phase is None:
        return None
    survey = forms.ask_for_one_item(
        [NEW_WORK, SURVEY],
        default=SURVEY
        if found["state"] == "bound" and found["binding"].get("survey_only")
        else NEW_WORK,
        prompt="What does this model hold?",
        title=TITLE,
    )
    if survey is None:
        return None
    options = host.design_options(doc)
    option = MAIN_MODEL
    if options:
        option = forms.ask_for_one_item(
            [MAIN_MODEL] + options,
            default=binding.default_option(found, options) or MAIN_MODEL,
            prompt="Which design option holds the new work?",
            title=TITLE,
        )
        if option is None:
            return None
    return {
        "phase": phase,
        "survey_only": survey == SURVEY,
        "design_option": "" if option == MAIN_MODEL else option,
    }


def binding_summary(choice):
    return "Phase: %s\nWhat the model holds: %s\nDesign option: %s" % (
        choice["phase"],
        SURVEY if choice["survey_only"] else NEW_WORK,
        choice["design_option"] or MAIN_MODEL,
    )


def record_binding(client, request):
    operation, args = request
    update = operation == "update"
    name = "update_job_model_binding" if update else "bind_job_model"
    reply = client.write(name, args)
    data = reply.get("data") if isinstance(reply, dict) else None
    binding_id = data.get("id") if isinstance(data, dict) else None
    if not params.is_job_id(binding_id):
        raise CraydlError("uncertain", "Craydl did not return a valid binding ID.")
    if update and binding_id != args["binding_id"]:
        raise CraydlError("protocol", "Craydl returned a different binding ID.")
    return binding_id


def main():
    doc = revit.doc
    try:
        host.require_project(doc)
        if host.is_template(doc):
            forms.alert(
                "This is a template. Create a project from it and link the project. "
                "Nothing was changed.",
                title=TITLE,
            )
            return
        bindings = host.binding_changes(host.project_parameters(doc))
    except Exception as error:
        forms.alert("%s\nNothing was changed." % error, title=TITLE)
        return
    try:
        client = host.connected_client()
    except Exception:
        forms.alert(
            "Could not read the connection. Run Connect first. Nothing was changed.",
            title=TITLE,
        )
        return
    if client is None:
        forms.alert("Run Connect first. Nothing was changed.", title=TITLE)
        return
    try:
        current = host.read_stamp(doc.ProjectInformation, JOB_GUID)
    except Exception as error:
        forms.alert("%s\nNothing was changed." % error, title=TITLE)
        return
    current_summary = ""
    if current:
        try:
            if not params.is_job_id(current):
                raise CraydlError(
                    "invalid_id", "The stored stamp is not a canonical job id."
                )
            reply = client.call_tool("job_lookup", {"job_id": current})
            job = reply.get("data") if isinstance(reply, dict) else None
            if not isinstance(job, dict) or job.get("id") != current:
                raise CraydlError("protocol", "Invalid current-job reply.")
            current_summary = summary(job) + "\nID: " + current
        except CraydlError as error:
            current_summary = "ID: %s\nCould not read current job (%s): %s" % (
                current,
                error.code,
                error.args[0],
            )
        forms.alert("Currently linked job\n" + current_summary, title=TITLE)
    query = forms.ask_for_string(
        prompt="Type part of a job name or address (up to 255 characters).",
        title=TITLE,
    )
    if query is None:
        return
    query = query.strip()
    if not query or len(query) > 255:
        forms.alert(
            "Enter between 1 and 255 characters. Nothing was changed.", title=TITLE
        )
        return
    try:
        page = client.call_tool("job_search", {"query": query, "limit": 20})
        data = page.get("data") if isinstance(page, dict) else None
        rows = data.get("records") if isinstance(data, dict) else None
        if not isinstance(rows, list) or len(rows) > 20:
            raise CraydlError("protocol", "Invalid job search reply.")
        jobs = []
        for row in rows:
            job = row.get("data") if isinstance(row, dict) else None
            if not isinstance(job, dict) or not params.is_job_id(job.get("id")):
                raise CraydlError("protocol", "Invalid job identity in search reply.")
            jobs.append(job)
    except CraydlError as error:
        forms.alert(
            "Job search failed (%s): %s\nNothing was changed."
            % (
                error.code,
                error.args[0],
            ),
            title=TITLE,
        )
        return
    if not jobs:
        forms.alert(
            "No jobs found. Try another name or address. Nothing was changed.",
            title=TITLE,
        )
        return
    if len(jobs) == 20 or page.get("complete") is False:
        forms.alert(
            "Showing at most 20 jobs. If your job is not listed, cancel and type more of "
            "the name or address to narrow the search.",
            title=TITLE,
        )
    labels = [
        "%s. %s | %s | %s | %s"
        % (
            index + 1,
            job.get("name") or "(unnamed)",
            job.get("customer_name") or "(not provided)",
            job.get("location") or "(not provided)",
            job.get("status") or "(not provided)",
        )
        for index, job in enumerate(jobs)
    ]
    choice = forms.SelectFromList.show(
        labels, title=TITLE, multiselect=False, button_name="Choose job"
    )
    if choice is None:
        return
    selected = jobs[labels.index(choice)]
    job_id = selected["id"]
    same_job = job_id == current
    try:
        blocked = host.project_information_blocked(doc)
    except Exception as error:
        forms.alert("%s\nNothing was changed." % error, title=TITLE)
        return
    if blocked == "owned":
        forms.alert(
            "Another user owns Project Information. Ask them to relinquish it and try again. "
            "Nothing was changed.",
            title=TITLE,
        )
        return
    if blocked == "out_of_date":
        forms.alert(
            "Project Information has changes in the central model. Reload latest, then run "
            "Link Job again. Nothing was changed.",
            title=TITLE,
        )
        return
    try:
        available = binding.available(client.list_tools())
        if available:
            records = client.read_all("job_model_bindings", {"job_id": job_id})
            stamp = host.read_stamp(doc.ProjectInformation, BINDING_GUID)
            identity = host.model_identity(doc)
            found = binding.state(records, stamp, identity)
            state, record = found["state"], found["binding"] or {}
            if state == "bound" and record.get("survey_only"):
                state = "bound_survey"
            binding_line = binding.TEXT[state].format(**record)
    except Exception as error:
        forms.alert(
            "Could not read the job's model binding: %s\nNothing was changed." % error,
            title=TITLE,
        )
        return

    request, binding_id = None, ""
    details = binding.TEXT["unavailable"]
    final_details = details
    if available:
        try:
            choice = ask_binding(doc, found)
            if choice is None:
                return
            request = binding.write_request(found, job_id, current, choice, identity)
        except Exception as error:
            forms.alert("%s\nNothing was changed." % error, title=TITLE)
            return
        if request is None and not bindings:
            forms.alert(
                "This model is already linked and bound to that job. Nothing was changed.",
                title=TITLE,
            )
            return

        final_details = binding_summary(choice)
        details = "Model: %s\n%s\n%s" % (identity["title"], final_details, binding_line)
        if state == "other_model":
            details += "\nThe job's binding will move to this model."
        if request is None:
            binding_id = record["id"]
            details += "\nCraydl already recorded this binding."
        else:
            details += "\nCraydl will record this binding."
    elif same_job and not bindings:
        forms.alert(
            "This model is already linked to that job. Nothing was changed.",
            title=TITLE,
        )
        return

    prompt = (
        "Link this model to this job?\n\n"
        + summary(selected)
        + "\nID: "
        + selected["id"]
    )
    if same_job:
        heading = "Keep this job link and add the missing fields?"
        if request is not None:
            heading = "Keep this job link and record the model binding?"
        prompt = heading + "\n\n" + current_summary
    elif current:
        prompt = (
            "Replace the current link?\n\nCurrent job\n"
            + current_summary
            + "\n\nNew job\n"
            + summary(selected)
            + "\nID: "
            + selected["id"]
        )
    if bindings:
        prompt += "\n\nCraydl fields to add or complete: " + ", ".join(
            row["name"] for row in bindings
        )
    if not forms.alert(
        prompt + "\n\n" + details + "\n\nThis does not save or sync the model.",
        title=TITLE,
        yes=True,
        no=True,
    ):
        return

    if request is not None:
        try:
            binding_id = record_binding(client, request)
        except CraydlError as error:
            if error.code == "uncertain":
                forms.alert(
                    "Craydl may have recorded the binding. Run Link Job again before "
                    "changing anything. Nothing was changed in the model.",
                    title=TITLE,
                )
            else:
                forms.alert("%s\nNothing was changed." % error, title=TITLE)
            return

    def edit():
        if host.read_stamp(doc.ProjectInformation, JOB_GUID) != current:
            raise ValueError(
                "The job link changed during selection. Run Link Job again."
            )
        host.bind_missing_parameters(doc, bindings)
        host.write_stamp(doc.ProjectInformation, JOB_GUID, job_id)
        if available or not same_job:
            host.write_stamp(doc.ProjectInformation, BINDING_GUID, binding_id)

    try:
        host.in_transaction(doc, "Craydl: link job", edit)
    except Exception as error:
        if request is not None:
            reason = "%s" % error
            if not reason.endswith((".", "!", "?")):
                reason += "."
            forms.alert(
                "Craydl recorded the binding, but the model was not changed: %s "
                "Run Link Job again." % reason,
                title=TITLE,
            )
        else:
            forms.alert(
                "Revit could not link the job: %s\nIf another user owns Project Information, "
                "ask them to relinquish it and try again. Nothing was changed." % error,
                title=TITLE,
            )
        return
    job_name = selected.get("name") or job_id
    if available:
        message = "Linked to %s.\n%s\nThe model was not saved or synced." % (
            job_name,
            final_details,
        )
    else:
        message = "Linked to %s. The model was not saved or synced.\n%s" % (
            job_name,
            final_details,
        )
    forms.alert(message, title=TITLE)


main()
