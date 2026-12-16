"""Read and export project drawings in Revit. No model changes."""

from __future__ import unicode_literals

from Autodesk.Revit import DB
from System import Int64
from System.Collections.Generic import List
from System.IO import File
from System.Net import WebException, WebRequest

from craydl_bridge import drawings


def revit_version(app):
    return app.VersionNumber


def has_unsaved_changes(doc):
    return doc.IsModified


def is_workshared(doc):
    return doc.IsWorkshared


def _number(element_id):
    # ElementId switched to 64 bits in Revit 2024.
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(element_id.IntegerValue)


def _ids(number):
    if hasattr(DB.ElementId, "Value"):
        number = Int64(number)
    ids = List[DB.ElementId]()
    ids.Add(DB.ElementId(number))
    return ids


def _dimension(block, parameter):
    value = block.get_Parameter(parameter)
    return value.AsDouble() if value and value.HasValue else None


def _paper(block):
    if block is None:
        return None
    return drawings.paper_text(
        _dimension(block, DB.BuiltInParameter.SHEET_WIDTH),
        _dimension(block, DB.BuiltInParameter.SHEET_HEIGHT),
    )


def read_drawings(doc):
    blocks = {}
    instances = (
        DB.FilteredElementCollector(doc)
        .OfCategory(DB.BuiltInCategory.OST_TitleBlocks)
        .WhereElementIsNotElementType()
    )
    for block in instances:
        owner = _number(block.OwnerViewId)
        if owner not in blocks or _number(block.Id) < _number(blocks[owner].Id):
            blocks[owner] = block

    sheets, views = [], []
    for sheet in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet):
        number = _number(sheet.Id)
        revision = sheet.GetCurrentRevision()
        sheets.append(
            dict(
                unique_id=sheet.UniqueId,
                element_id=number,
                number=sheet.SheetNumber,
                name=sheet.Name,
                placeholder=sheet.IsPlaceholder,
                printable=sheet.CanBePrinted,
                paper=_paper(blocks.get(number)),
                revision=sheet.GetRevisionNumberOnSheet(revision)
                if revision != DB.ElementId.InvalidElementId
                else None,
            )
        )
    for view in DB.FilteredElementCollector(doc).OfClass(DB.View):
        kind = view.ViewType.ToString()
        if not view.IsTemplate and kind in drawings.EXPORTABLE_VIEW_TYPES:
            views.append(
                dict(
                    unique_id=view.UniqueId,
                    element_id=_number(view.Id),
                    name=view.Name,
                    view_type=kind,
                    printable=view.CanBePrinted,
                )
            )
    return dict(sheets=sheets, views=views)


def export_pdf(doc, element_id, folder, stem):
    preset = drawings.PRESET["pdf"]
    options = DB.PDFExportOptions()
    try:
        # Default uses the sheet's own size, not a fixed printer paper size.
        options.PaperFormat = DB.ExportPaperFormat.Default
        options.PaperPlacement = DB.PaperPlacementType.Center
        options.ColorDepth = DB.ColorDepthType.Color
        options.AlwaysUseRaster = not preset["vector"]
        options.HideCropBoundaries = preset["hide_crop"]
        options.HideScopeBoxes = preset["hide_scope"]
        options.HideReferencePlane = preset["hide_reference_planes"]
        options.Combine = True
        options.FileName = stem
        return doc.Export(folder, _ids(element_id), options)
    finally:
        options.Dispose()


def export_dwg(doc, element_id, folder, stem):
    preset = drawings.PRESET["dwg"]
    setup = preset["setup"]
    options = DB.DWGExportOptions.GetPredefinedOptions(doc, setup) if setup else None
    note = None
    if options is None:
        options = DB.DWGExportOptions()
        note = drawings.DWG_DEFAULT_NOTE
    try:
        if note:
            options.SharedCoords = preset["coordinates"] == "shared"
        options.MergedViews = preset["merged_views"]
        return doc.Export(folder, stem, _ids(element_id), options), note
    finally:
        options.Dispose()


def put_file(url, path, content_type):
    """Stream a signed PUT directly to storage, separate from the MCP client."""
    request = WebRequest.CreateHttp(url)
    request.Method = "PUT"
    request.ContentType = content_type
    request.AllowAutoRedirect = False
    request.SendChunked = False
    request.AllowWriteStreamBuffering = False
    request.Timeout = request.ReadWriteTimeout = 600000
    source = File.OpenRead(path)
    try:
        request.ContentLength = source.Length
        stream = request.GetRequestStream()
        try:
            source.CopyTo(stream)
        finally:
            stream.Close()
    finally:
        source.Close()
    try:
        response = request.GetResponse()
    except WebException as error:
        if error.Response is not None:
            error.Response.Close()
        raise
    try:
        if int(response.StatusCode) != 200:
            raise IOError("Upload failed.")
    finally:
        response.Close()
