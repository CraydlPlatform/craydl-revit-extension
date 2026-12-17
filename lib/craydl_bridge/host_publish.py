"""Read the cloud model and Autodesk's Publish Settings without editing them."""

from __future__ import unicode_literals

import clr
import System
from Autodesk.Revit.DB import ElementId, ViewSheet, ViewSheetSet
from Autodesk.Revit.DB.ExtensibleStorage import Schema
from System import Guid
from System.Collections.Generic import IList


def is_cloud_model(doc):
    return doc.IsModelInCloud


def publish_settings(doc):
    # Autodesk's storage is undocumented. An unreadable selection is not empty.
    try:
        schema = Schema.Lookup(Guid("57c66e83-4651-496b-aebb-69d085752c1b"))
        if schema is None:
            return {"state": "none"}
        if not schema.ReadAccessGranted():
            return {"state": "unknown"}
        entity = doc.ProjectInformation.GetEntity(schema)
        if not entity.IsValid():
            return {"state": "none"}
        field = schema.GetField("ExportViewViewSheetSetIdList")
        if field is None:
            return {"state": "unknown"}
        if field.ValueType == clr.GetClrType(System.Int32):
            ids = [ElementId(System.Int64(v)) for v in entity.Get[IList[int]](field)]
        elif field.ValueType == clr.GetClrType(ElementId):
            ids = entity.Get[IList[ElementId]](field)
        else:
            return {"state": "unknown"}

        sets = []
        for element_id in ids:
            selected = doc.GetElement(element_id)
            if not isinstance(selected, ViewSheetSet):
                continue
            sheets = views = 0
            for view in selected.Views:
                if isinstance(view, ViewSheet):
                    sheets += 1
                else:
                    views += 1
            sets.append(dict(name=selected.Name, sheets=sheets, views=views))
        sets.sort(key=lambda item: item["name"])
        return {"state": "read", "sets": sets}
    except Exception:
        return {"state": "unknown"}
