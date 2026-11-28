"""Explicit Autodesk Inventor COM integer constants, Translator CLSIDs, and version mappings.

This module eliminates any dependency on win32com.client.gencache or
win32com.client.constants so automation stays stable across side-by-side
Autodesk Inventor installations (2021-2027, Major 25-31).
"""

from __future__ import annotations

from enum import IntEnum


class DocumentTypeEnum(IntEnum):
    """Autodesk Inventor DocumentTypeEnum values."""

    kUnknownDocumentObject = 12289
    kPartDocumentObject = 12290
    kAssemblyDocumentObject = 12291
    kDrawingDocumentObject = 12292
    kPresentationDocumentObject = 12293
    kDesignElementDocumentObject = 12294
    kForeignModelDocumentObject = 12295
    kSATFileDocumentObject = 12296
    kNoDocument = 12297


class PartFeatureOperationEnum(IntEnum):
    """Autodesk Inventor PartFeatureOperationEnum values."""

    kJoinOperation = 20481
    kCutOperation = 20482
    kIntersectOperation = 20483
    kSurfaceOperation = 20484
    kNewBodyOperation = 20485


class PartFeatureExtentDirectionEnum(IntEnum):
    """Autodesk Inventor PartFeatureExtentDirectionEnum values."""

    kPositiveExtentDirection = 20993
    kNegativeExtentDirection = 20994
    kSymmetricExtentDirection = 20995


class ExtentTypeEnum(IntEnum):
    """Autodesk Inventor PartFeatureExtentEnum / extent type values."""

    kDistanceExtent = 20737
    kToNextExtent = 20738
    kToExtent = 20739
    kFromToExtent = 20740
    kThroughAllExtent = 20741
    kAngleExtent = 20742
    kFullSweepExtent = 20743


class ViewOrientationTypeEnum(IntEnum):
    """Autodesk Inventor ViewOrientationTypeEnum values."""

    kTopViewOrientation = 10754
    kRightViewOrientation = 10755
    kBackViewOrientation = 10756
    kBottomViewOrientation = 10757
    kLeftViewOrientation = 10758
    kIsoTopRightViewOrientation = 10759
    kIsoTopLeftViewOrientation = 10760
    kIsoBottomRightViewOrientation = 10761
    kIsoBottomLeftViewOrientation = 10762
    kFrontViewOrientation = 10764
    kCurrentViewOrientation = 10765
    kDefaultViewOrientation = 10766
    kArbitraryViewOrientation = 10767


class DrawingViewStyleEnum(IntEnum):
    """Autodesk Inventor DrawingViewStyleEnum values."""

    kHiddenLineDrawingViewStyle = 32257
    kHiddenLineRemovedDrawingViewStyle = 32258
    kShadedDrawingViewStyle = 32259
    kFromBaseDrawingViewStyle = 32260
    kShadedHiddenLineDrawingViewStyle = 32261


class ProjectionTypeEnum(IntEnum):
    """Autodesk Inventor drafting projection angle enum values."""

    kFirstAngleProjection = 41729
    kThirdAngleProjection = 41730


class UnitsTypeEnum(IntEnum):
    """Autodesk Inventor UnitsTypeEnum values for length, angle, and mass."""

    kDefaultDisplayLengthUnits = 11265
    kDatabaseLengthUnits = 11266
    kCentimeterLengthUnits = 11268
    kMillimeterLengthUnits = 11269
    kMeterLengthUnits = 11270
    kMicronLengthUnits = 11271
    kInchLengthUnits = 11272
    kFootLengthUnits = 11273
    kDefaultDisplayAngleUnits = 11274
    kDatabaseAngleUnits = 11275
    kRadianAngleUnits = 11276
    kDegreeAngleUnits = 11277
    kDefaultDisplayMassUnits = 11280
    kDatabaseMassUnits = 11281
    kKilogramMassUnits = 11283
    kGramMassUnits = 11284


class IOMechanismEnum(IntEnum):
    """Autodesk Inventor IOMechanismEnum values for Translator Add-ins."""

    kFileBrowseIOMechanism = 13059
    kDataObjectIOMechanism = 13060
    kUnspecifiedIOMechanism = 13061


class MediumTypeEnum(IntEnum):
    """Autodesk Inventor MediumTypeEnum values for DataMedium."""

    kFileNameMedium = 56577
    kDataObjectMedium = 56578
    kStreamMedium = 56579


class PrintRangeEnum(IntEnum):
    """Autodesk Inventor PrintRangeEnum values (PDF Sheet_Range option)."""

    kPrintCurrentSheet = 14081
    kPrintAllSheets = 14082
    kPrintSheetRange = 14083


class ApplicationAddInTypeEnum(IntEnum):
    """Autodesk Inventor ApplicationAddInTypeEnum values."""

    kStandardApplicationAddIn = 18689
    kTranslationApplicationAddIn = 18690


# Top-level aliases for convenient direct imports
kUnknownDocumentObject = int(DocumentTypeEnum.kUnknownDocumentObject)
kPartDocumentObject = int(DocumentTypeEnum.kPartDocumentObject)
kAssemblyDocumentObject = int(DocumentTypeEnum.kAssemblyDocumentObject)
kDrawingDocumentObject = int(DocumentTypeEnum.kDrawingDocumentObject)
kPresentationDocumentObject = int(DocumentTypeEnum.kPresentationDocumentObject)

kJoinOperation = int(PartFeatureOperationEnum.kJoinOperation)
kCutOperation = int(PartFeatureOperationEnum.kCutOperation)
kIntersectOperation = int(PartFeatureOperationEnum.kIntersectOperation)
kSurfaceOperation = int(PartFeatureOperationEnum.kSurfaceOperation)
kNewBodyOperation = int(PartFeatureOperationEnum.kNewBodyOperation)

kPositiveExtentDirection = int(PartFeatureExtentDirectionEnum.kPositiveExtentDirection)
kNegativeExtentDirection = int(PartFeatureExtentDirectionEnum.kNegativeExtentDirection)
kSymmetricExtentDirection = int(PartFeatureExtentDirectionEnum.kSymmetricExtentDirection)

kFirstAngleProjection = int(ProjectionTypeEnum.kFirstAngleProjection)
kThirdAngleProjection = int(ProjectionTypeEnum.kThirdAngleProjection)

# Verified Autodesk Inventor Translator Add-in CLSIDs
STEP_TRANSLATOR_CLSID = "{90AF7F40-0C01-11D5-8E83-0010B541CD80}"
PDF_TRANSLATOR_CLSID = "{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}"

TRANSLATOR_CLSIDS: dict[str, str] = {
    "STEP": STEP_TRANSLATOR_CLSID,
    "PDF": PDF_TRANSLATOR_CLSID,
}

# SoftwareVersion.Major -> Autodesk Inventor Release Year
MIN_SUPPORTED_MAJOR = 25
MAJOR_TO_YEAR: dict[int, int] = {
    25: 2021,
    26: 2022,
    27: 2023,
    28: 2024,
    29: 2025,
    30: 2026,
    31: 2027,
}

DOCUMENT_TYPE_NAMES: dict[int, str] = {
    int(DocumentTypeEnum.kUnknownDocumentObject): "Unknown",
    int(DocumentTypeEnum.kPartDocumentObject): "Part",
    int(DocumentTypeEnum.kAssemblyDocumentObject): "Assembly",
    int(DocumentTypeEnum.kDrawingDocumentObject): "Drawing",
    int(DocumentTypeEnum.kPresentationDocumentObject): "Presentation",
    int(DocumentTypeEnum.kDesignElementDocumentObject): "DesignElement",
    int(DocumentTypeEnum.kForeignModelDocumentObject): "ForeignModel",
    int(DocumentTypeEnum.kSATFileDocumentObject): "SATFile",
    int(DocumentTypeEnum.kNoDocument): "NoDocument",
}

UNITS_TYPE_NAMES: dict[int, str] = {
    int(UnitsTypeEnum.kCentimeterLengthUnits): "cm",
    int(UnitsTypeEnum.kMillimeterLengthUnits): "mm",
    int(UnitsTypeEnum.kMeterLengthUnits): "m",
    int(UnitsTypeEnum.kMicronLengthUnits): "um",
    int(UnitsTypeEnum.kInchLengthUnits): "in",
    int(UnitsTypeEnum.kFootLengthUnits): "ft",
    int(UnitsTypeEnum.kRadianAngleUnits): "rad",
    int(UnitsTypeEnum.kDegreeAngleUnits): "deg",
    int(UnitsTypeEnum.kKilogramMassUnits): "kg",
    int(UnitsTypeEnum.kGramMassUnits): "g",
}


def major_to_year(major: int) -> int | None:
    """Map Inventor SoftwareVersion.Major (25..31) to release year (2021..2027)."""
    if major in MAJOR_TO_YEAR:
        return MAJOR_TO_YEAR[major]
    if major >= MIN_SUPPORTED_MAJOR:
        return 1996 + major
    return None


def document_type_name(doc_type: int) -> str:
    """Return an English display label for an Inventor DocumentTypeEnum integer."""
    return DOCUMENT_TYPE_NAMES.get(int(doc_type), f"Unknown({doc_type})")


def units_type_name(units_type: int) -> str:
    """Return a concise unit symbol for an Inventor UnitsTypeEnum integer."""
    return UNITS_TYPE_NAMES.get(int(units_type), f"UnitsType({units_type})")
