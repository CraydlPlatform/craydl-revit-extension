"""Confirm a drawing list and fulfil the linked job's requests in this session."""

from __future__ import unicode_literals

import os
import shutil
import tempfile

from pyrevit import forms, revit

from craydl_bridge import __version__, binding, drawings, host_export, params
from craydl_bridge.client import CraydlError
from craydl_bridge.drawings import TEXT


def alert(text, **options):
    return forms.alert(text, title="Export Drawings", **options)


def send_list(client, start, model):
    stage = "list_start"
    k = n = None
    try:
        reply = client.write("start_drawing_list", start)
        data = reply.get("data")
        list_id = data.get("id") if isinstance(data, dict) else None
        if not params.is_job_id(list_id):
            raise CraydlError("uncertain", TEXT["list_start_uncertain"])
        stage = "list_entries"
        job_id = start["job_id"]
        batches = drawings.entry_args(job_id, list_id, model)
        n = len(batches)
        for k, args in enumerate(batches, 1):
            client.write("add_drawing_list_entries", args)
        stage = "list_complete"
        client.write(
            "complete_drawing_list", dict(job_id=job_id, drawing_list_id=list_id)
        )
    except CraydlError as error:
        alert(drawings.refusal(stage, error, k, n))
        return False
    except ValueError as error:
        alert(error.args[0])
        return False
    return True


def export_files(doc, exports, folders, failed):
    done, files = [], {}
    for export in exports:
        item_id = export["item_id"]
        fmt = export["format"]
        name = export["file_name"]
        try:
            # Isolate any side files Revit creates from every other export.
            folder = tempfile.mkdtemp()
            folders.append(folder)
            args = (doc, export["element_id"], folder, name.rsplit(".", 1)[0])
            if fmt == "dwg":
                ok, note = host_export.export_dwg(*args)
            else:
                ok, note = host_export.export_pdf(*args), None
            path = os.path.join(folder, name)
            if ok:
                size = os.path.getsize(path)
        except Exception:
            ok = False
        if not ok:
            failed.append(dict(item_id=item_id, reason="export_failed"))
            continue
        files[item_id] = (path, drawings.CONTENT_TYPES[fmt])
        done.append(drawings.upload_row(export, size, note))
    batches, rejected = drawings.batches(done)
    failed.extend(rejected)
    return batches, files


def upload(client, target, batch, files, failed, lines):
    ids = [row["item_id"] for row in batch]
    try:
        reply = client.write("add_drawing_export_uploads", dict(target, uploads=batch))
        links = drawings.upload_urls(reply, ids)
    except CraydlError as error:
        lines.append(drawings.refusal("uploads", error))
        if error.code == "uncertain":
            return False
        failed.extend(dict(item_id=i, reason="upload_failed") for i in ids)
        return True
    except ValueError:
        lines.append(TEXT["uploads_uncertain"])
        return False
    for item_id in ids:
        path, content_type = files[item_id]
        try:
            host_export.put_file(links[item_id], path, content_type)
        except Exception:
            # Do not include a storage exception (possibly a signed URL).
            failed.append(dict(item_id=item_id, reason="upload_failed"))
    return True


def fulfil(client, doc, target, items, plan, lines):
    try:
        client.write("claim_drawing_export", target)
    except CraydlError as error:
        lines.append(drawings.refusal("claim", error))
        return

    failed = list(plan["failed"])
    folders = []
    try:
        batches, files = export_files(doc, plan["exports"], folders, failed)
        for batch in batches:
            if not upload(client, target, batch, files, failed, lines):
                return
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)

    for failure in failed:
        failure["reason"] = failure["reason"][:120]
    try:
        client.write("complete_drawing_export", dict(target, failed=failed))
    except CraydlError as error:
        lines.append(drawings.refusal("complete", error))
        return
    sent = len(items) - len(failed)
    if not failed:
        lines.append(TEXT["request_done"].format(n=sent, m=len(items)))
        return
    names = {row["item_id"]: row["file_name"] for row in plan["exports"]}
    for item in items:
        if item["item_id"] not in names:
            names[item["item_id"]] = drawings.file_name(item, item["format"], set())
    failures = [
        TEXT["failure"].format(name=names[row["item_id"]], reason=row["reason"])
        for row in failed
    ]
    line = TEXT["request_partial" if sent else "request_failed"]
    lines.append(line.format(n=sent, m=len(items), failures="\n".join(failures)))


def requests(client, job):
    history = client.read_all("job_drawing_exports", job)
    pending = []
    seen = set()
    # History is newest first. Never claim a repeated page-boundary row twice.
    for row in reversed(history):
        if row["state"] not in ("waiting", "exporting") or row["id"] in seen:
            continue
        seen.add(row["id"])
        target = dict(job, export_request_id=row["id"])
        items = client.read_all("drawing_export_items", target)
        pending.append((row, target, items))
    return pending


def preview(pending, model):
    plans = []
    for row, target, items in pending:
        plan = drawings.plan(row, items, model)
        line = TEXT["request"].format(
            who=row.get("requested_by_name") or row.get("requested_by") or "-",
            when=row["created_at"],
            pdf=sum(item["format"] == "pdf" for item in items),
            dwg=sum(item["format"] == "dwg" for item in items),
        )
        if "skip" in plan:
            key = "skipped_preset" if plan["skip"] == "preset" else "skipped_binding"
            line += " " + TEXT[key]
        plans.append((line, target, items, plan))
    return plans


def main():
    # Gate before importing the shared host, which uses newer Revit API types.
    version = host_export.revit_version(__revit__.Application)  # noqa: F821
    if int(version) < 2022:
        alert(TEXT["old_revit"])
        return
    from craydl_bridge import host

    doc = revit.doc
    try:
        host.require_project(doc)
    except Exception as error:
        alert("%s Nothing was sent." % error)
        return
    try:
        client = host.connected_client()
    except Exception:
        client = None
    if client is None:
        alert(TEXT["connect"])
        return
    try:
        job_id = host.read_stamp(doc.ProjectInformation, drawings.JOB_GUID)
    except Exception:
        job_id = None
    if not params.is_job_id(job_id):
        alert(TEXT["link"])
        return
    job = dict(job_id=job_id)
    try:
        info = client.call_tool("job_lookup", job)["data"]
        if info.get("id") != job_id:
            alert(TEXT["link"])
            return
        if not drawings.available(client.list_tools()):
            alert(TEXT["no_tools"])
            return
        records = client.read_all("job_model_bindings", job)
        stamp = host.read_stamp(doc.ProjectInformation, drawings.BINDING_GUID)
        identity = host.model_identity(doc)
        current = binding.state(records, stamp, identity)
        if current["state"] != "bound":
            alert(drawings.binding_stop(current))
            return
        if host_export.has_unsaved_changes(doc):
            key = "unsaved_workshared" if host_export.is_workshared(doc) else "unsaved"
            alert(TEXT[key])
            return
        pending = requests(client, job)
        found = host_export.read_drawings(doc)
        found["binding_id"] = current["binding"]["id"]
        model = drawings.entries(found)
        plans = preview(pending, model)
    except Exception as error:
        alert("%s Nothing was sent." % error)
        return
    try:
        start = drawings.list_start_args(
            job_id, model["binding_id"], version, __version__, identity["title"], model
        )
    except ValueError as error:
        alert(error.args[0])
        return
    counts = dict(
        job=info.get("name") or job_id,
        sheets=len(model["sheets"]),
        views=len(model["views"]),
    )
    summary = "\n".join(p[0] for p in plans) or TEXT["nothing_waiting"]
    if not alert(TEXT["confirm"].format(requests=summary, **counts), yes=True, no=True):
        return
    if not send_list(client, start, model):
        return
    lines = [TEXT["list_sent"].format(**counts)]
    if not plans:
        lines.append(TEXT["nothing_waiting"])
    for line, target, items, plan in plans:
        lines.append(line)
        if "skip" not in plan:
            fulfil(client, doc, target, items, plan, lines)
    alert(TEXT["summary"].format(results="\n".join(lines)))


main()
