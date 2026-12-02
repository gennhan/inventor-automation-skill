"""Explicit Autodesk Inventor COM integer constants, Translator CLSIDs, and version mappings.

This module eliminates any dependency on win32com.client.gencache or
win32com.client.constants so automation stays stable across side-by-side
Autodesk Inventor installations (2021-2027, Major 25-31).

All integer values below are verified against the official Autodesk Inventor
Object Library COM TypeLib ({D98A091D-3A0F-4C3E-B36E-61F62068D488}).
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
    kNestingDocument = 12298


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
    """Autodesk Inventor PartFeatureExtentEnum values (TypeLib verified)."""

    kDistanceExtent = 20737
    kAngleExtent = 20738
    kFullSweepExtent = 20739
    kToNextExtent = 20740
    kToExtent = 20741
    kFromToExtent = 20742
    kThroughAllExtent = 20743
    kPitchAndRevolutionCoilExtent = 20744
    kRevolutionAndHeightCoilExtent = 20745
    kPitchAndHeightCoilExtent = 20746
    kSpiralCoilExtent = 20747
    kFlangeDistanceExtent = 20748
    kFlangeToExtent = 20749
    kFlangeLegacyDistanceExtent = 20750
    kEdgeWidthExtent = 20751
    kWidthOffsetWidthExtent = 20752
    kOffsetWidthExtent = 20753
    kFromToWidthExtent = 20754
    kCenteredWidthExtent = 20755
    kCutAcrossBendsExtent = 20756
    kDistanceFromFaceExtent = 20757


class ViewOrientationTypeEnum(IntEnum):
    """Autodesk Inventor ViewOrientationTypeEnum values (TypeLib verified)."""

    kDefaultViewOrientation = 10753
    kTopViewOrientation = 10754
    kRightViewOrientation = 10755
    kBackViewOrientation = 10756
    kBottomViewOrientation = 10757
    kLeftViewOrientation = 10758
    kIsoTopRightViewOrientation = 10759
    kIsoTopLeftViewOrientation = 10760
    kIsoBottomRightViewOrientation = 10761
    kIsoBottomLeftViewOrientation = 10762
    kArbitraryViewOrientation = 10763
    kFrontViewOrientation = 10764
    kCurrentViewOrientation = 10765
    kSavedCameraViewOrientation = 10766
    kFlatPivotRightViewOrientation = 10767
    kFlatPivotLeftViewOrientation = 10768
    kFlatPivot180ViewOrientation = 10769
    kFlatBacksideViewOrientation = 10770
    kFlatBacksidePivotRightViewOrientation = 10771
    kFlatBacksidePivotLeftViewOrientation = 10772
    kFlatBacksidePivot180ViewOrientation = 10773


class DisplayModeEnum(IntEnum):
    """Autodesk Inventor DisplayModeEnum values for View.DisplayMode (TypeLib verified)."""

    kWireframeRendering = 8706
    kHiddenEdgeRendering = 8707
    kShadedWithHiddenEdgesRendering = 8707
    kShadedRendering = 8708
    kRealisticRendering = 8709
    kShadedWithEdgesRendering = 8710
    kWireframeNoHiddenEdges = 8711
    kWireframeWithHiddenEdgesRendering = 8712
    kMonochromeRendering = 8713
    kWatercolorRendering = 8714
    kIllustrationRendering = 8715
    kTechnicalIllustrationRendering = 8716


class STEPApplicationProtocolEnum(IntEnum):
    """Autodesk Inventor STEP Translator ApplicationProtocolType option values."""

    AP203 = 2
    AP214 = 3
    AP242 = 5


class STLExportUnitsEnum(IntEnum):
    """Autodesk Inventor STL/OBJ Translator ExportUnits option values."""

    kSTLUnitsInch = 2
    kSTLUnitsFoot = 3
    kSTLUnitsCentimeter = 4
    kSTLUnitsMillimeter = 5
    kSTLUnitsMeter = 6
    kSTLUnitsMicron = 7


class STLResolutionEnum(IntEnum):
    """Autodesk Inventor STL/OBJ Translator Resolution option values."""

    kSTLResolutionHigh = 0
    kSTLResolutionMedium = 1
    kSTLResolutionLow = 2
    kSTLResolutionCustom = 3
    kSTLResolutionBRep = 4


class STLOutputFileTypeEnum(IntEnum):
    """Autodesk Inventor STL Translator OutputFileType option values."""

    kSTLOutputBinary = 0
    kSTLOutputASCII = 1


class DrawingViewStyleEnum(IntEnum):
    """Autodesk Inventor DrawingViewStyleEnum values (TypeLib verified)."""

    kHiddenLineDrawingViewStyle = 32257
    kHiddenLineRemovedDrawingViewStyle = 32258
    kShadedDrawingViewStyle = 32259
    kFromBaseDrawingViewStyle = 32260
    kShadedHiddenLineDrawingViewStyle = 32261


class DrawingViewTypeEnum(IntEnum):
    """Autodesk Inventor DrawingViewTypeEnum values (TypeLib verified)."""

    kDefaultDrawingViewType = 10497
    kCustomDrawingViewType = 10498
    kAuxiliaryDrawingViewType = 10499
    kOLEAttachmentDrawingViewType = 10500
    kStandardDrawingViewType = 10501
    kDetailDrawingViewType = 10502
    kSectionDrawingViewType = 10503
    kProjectedDrawingViewType = 10504
    kDraftDrawingViewType = 10505
    kAssociativeDraftDrawingViewType = 10506
    kOverlayDrawingViewType = 10507


class DrawingViewAlignmentEnum(IntEnum):
    """Autodesk Inventor DrawingViewAlignmentEnum values (TypeLib verified)."""

    kHorizontalViewAlignment = 80641
    kVerticalViewAlignment = 80642
    kInPositionViewAlignment = 80643


class DrawingSheetSizeEnum(IntEnum):
    """Autodesk Inventor DrawingSheetSizeEnum values (TypeLib verified)."""

    kDefaultDrawingSheetSize = 9985
    kCustomDrawingSheetSize = 9986
    kADrawingSheetSize = 9987
    kBDrawingSheetSize = 9988
    kCDrawingSheetSize = 9989
    kDDrawingSheetSize = 9990
    kEDrawingSheetSize = 9991
    kFDrawingSheetSize = 9992
    kA0DrawingSheetSize = 9993
    kA1DrawingSheetSize = 9994
    kA2DrawingSheetSize = 9995
    kA3DrawingSheetSize = 9996
    kA4DrawingSheetSize = 9997


class PageOrientationTypeEnum(IntEnum):
    """Autodesk Inventor PageOrientationTypeEnum values (TypeLib verified)."""

    kDefaultPageOrientation = 10241
    kLandscapePageOrientation = 10242
    kPortraitPageOrientation = 10243


class TitleBlockLocationEnum(IntEnum):
    """Autodesk Inventor TitleBlockLocationEnum values (TypeLib verified)."""

    kTopLeftPosition = 29441
    kTopRightPosition = 29442
    kBottomLeftPosition = 29443
    kBottomRightPosition = 29444


class DecimalMarkerTypeEnum(IntEnum):
    """Autodesk Inventor DecimalMarkerTypeEnum values (TypeLib verified)."""

    kPeriodDecimalMarker = 41473
    kCommaDecimalMarker = 41474


class HorizontalTextAlignmentEnum(IntEnum):
    """Autodesk Inventor HorizontalTextAlignmentEnum values (TypeLib verified)."""

    kAlignTextCenter = 19969
    kAlignTextLeft = 19970
    kAlignTextRight = 19971


class VerticalTextAlignmentEnum(IntEnum):
    """Autodesk Inventor VerticalTextAlignmentEnum values (TypeLib verified)."""

    kAlignTextMiddle = 25601
    kAlignTextUpper = 25602
    kAlignTextLower = 25603
    kAlignTextBaseline = 25604


class DimensionTypeEnum(IntEnum):
    """Autodesk Inventor DimensionTypeEnum values for Drawing GeneralDimensions (TypeLib verified)."""

    kAlignedDimensionType = 60161
    kHorizontalDimensionType = 60162
    kVerticalDimensionType = 60163
    kArcLengthDimensionType = 60164
    kSymmetricDimensionType = 60165
    kDiametricDimensionType = 60166
    kLinearForeshortenedDimensionType = 60167
    kArcLengthForeshortenedDimensionType = 60168
    kAngularDimensionType = 60169
    kAngularForeshortenedDimensionType = 60170
    kParallelDiametricDimensionType = 60171
    kAlignedToCurveDimensionType = 60172
    kNormalToCurveDimensionType = 60173


class PointIntentEnum(IntEnum):
    """Autodesk Inventor PointIntentEnum values for Sheet.CreateGeometryIntent (TypeLib verified)."""

    kStartPointIntent = 57857
    kEndPointIntent = 57858
    kMidPointIntent = 57859
    kCenterPointIntent = 57860
    kCircularLeftPointIntent = 57861
    kCircularRightPointIntent = 57862
    kCircularTopPointIntent = 57863
    kCircularBottomPointIntent = 57864
    kAxisStartPointIntent = 57865
    kAxisMidPointIntent = 57866
    kAxisEndPointIntent = 57867
    kPlanarFaceCenterPointIntent = 57868
    kTopLeftPointIntent = 57869
    kTopMiddlePointIntent = 57870
    kTopRightPointIntent = 57871
    kBottomLeftPointIntent = 57872
    kBottomMiddlePointIntent = 57873
    kBottomRightPointIntent = 57874
    kLeftMiddlePointIntent = 57875
    kRightMiddlePointIntent = 57876


class IntentTypeEnum(IntEnum):
    """Autodesk Inventor IntentTypeEnum values (TypeLib verified)."""

    kPointEnumIntent = 58113
    kPoint2dIntent = 58114
    kParameterIntent = 58115
    kGeometryIntent = 58116
    kNoPointIntent = 58117
    kPointIntent = 58118


class Curve2dTypeEnum(IntEnum):
    """Autodesk Inventor Curve2dTypeEnum values for 2D DrawingCurve geometry (TypeLib verified)."""

    kUnknownCurve2d = 5249
    kLineCurve2d = 5250
    kLineSegmentCurve2d = 5251
    kCircleCurve2d = 5252
    kCircularArcCurve2d = 5253
    kEllipseFullCurve2d = 5254
    kEllipticalArcCurve2d = 5255
    kBSplineCurve2d = 5256
    kPolylineCurve2d = 5257


class DrawingEdgeTypeEnum(IntEnum):
    """Autodesk Inventor DrawingEdgeTypeEnum values for DrawingCurve.EdgeType (TypeLib verified)."""

    kThreadEdge = 82689
    kBendUpEdge = 82690
    kBendDownEdge = 82691
    kBendExtentEdge = 82692
    kPunchDownEdge = 82693
    kTangentEdge = 82694
    kUnknownEdge = 82695
    kPunchUpEdge = 82696
    kContourRollEdge = 82697


class CentermarkTypeEnum(IntEnum):
    """Autodesk Inventor CentermarkTypeEnum values (TypeLib verified)."""

    kRegularCentermarkType = 63233
    kWorkFeatureCentermarkType = 63234
    kCenterOfGravityCentermarkType = 63237
    kPunchFeatureCentermarkType = 63238
    kRecoveredPunchFeatureCentermarkType = 63239


class CenterlineTypeEnum(IntEnum):
    """Autodesk Inventor CenterlineTypeEnum values (TypeLib verified)."""

    kRegularCenterlineType = 62977
    kBisectorCenterlineType = 62978
    kWorkFeatureCenterlineType = 62979
    kCenteredPatternCenterlineType = 62980


class GeometricCharacteristicEnum(IntEnum):
    """Autodesk Inventor GeometricCharacteristicEnum values for FeatureControlFrameRows (TypeLib verified)."""

    kStraightness = 1
    kFlatness = 2
    kCircularity = 4
    kProfileOfAnyLine = 8
    kProfileOfAnySurface = 16
    kAngularity = 32
    kPerpendicularity = 64
    kParallelism = 128
    kPosition = 256
    kConcentricityAndCoaxiality = 512
    kCircularRunout = 1024
    kSymmetry = 2048
    kTotalRunout = 4096
    kCylindricity = 8192
    kParallelProfile = 16384
    kAxisIntersection = 32768
    kCircularRunoutFilled = 65536
    kTotalRunoutFilled = 131072
    kProfileOfASection = 262144
    kAxiality = 524288


class MaterialConditionEnum(IntEnum):
    """Autodesk Inventor MaterialConditionEnum values (TypeLib verified)."""

    kMaterialConditionNotSpecified = 114177
    kRegardlessOfFeatureSizeMaterialCondition = 114178
    kMaximumMaterialCondition = 114179
    kLeastMaterialCondition = 114180


class MaterialRemovalModifierEnum(IntEnum):
    """Autodesk Inventor MaterialRemovalModifierEnum bitmask values for FCF modifiers (TypeLib verified)."""

    kMaximumMaterialConditionModifier = 1
    kLeastMaterialConditionModifier = 2
    kProjectedToleranceZoneModifier = 4
    kTangentPlaneModifier = 8
    kFreeStateModifier = 16
    kRegardlessOfFeatureSizeModifier = 32
    kStatisticalToleranceModifier = 64
    kBetweenModifier = 128
    kDiameterModifier = 256
    kEnvelopeRequirementModifier = 512
    kReciprocityModifier = 1024
    kSquareModifier = 2048
    kUnequallyDisposedModifier = 4096
    kContinuousFeatureModifier = 8192
    kMedianFeatureModifier = 16384
    kFromToModifier = 32768


class SurfaceTextureTypeEnum(IntEnum):
    """Autodesk Inventor SurfaceTextureTypeEnum values (TypeLib verified)."""

    kBasicSurfaceType = 76801
    kMaterialRemovalRequiredSurfaceType = 76802
    kMaterialRemovalProhibitedSurfaceType = 76803


class LayDirectionTypeEnum(IntEnum):
    """Autodesk Inventor LayDirectionTypeEnum bitmask values for SurfaceTextureSymbols (TypeLib verified)."""

    kParallelToPlaneOfProjection = 1
    kPerpendicularToPlaneOfProjection = 2
    kAngularInBothDirections = 4
    kMultidirectional = 8
    kCircularRelativeToCenter = 16
    kRadialRelativeToCenter = 32
    kParticulateNondirectional = 64


class ArrowheadTypeEnum(IntEnum):
    """Autodesk Inventor ArrowheadTypeEnum values for Leaders and Datum Identifiers (TypeLib verified)."""

    kAsStyleArrowheadType = 71937
    kOpenArrowheadType = 71938
    kBlankArrowheadType = 71939
    kClosedArrowheadType = 71940
    kFilledArrowheadType = 71941
    kHalf1FilledArrowheadType = 71942
    kHalf2FilledArrowheadType = 71943
    kFlaredArrowheadType = 71944
    kHalf1FlaredArrowheadType = 71945
    kHalf2FlaredArrowheadType = 71946
    kCircleArrowheadType = 71947
    kNoneArrowheadType = 71948
    kSmallDotArrowheadType = 71949
    kLargeDotArrowheadType = 71950
    kObliqueArrowheadType = 71951
    kOriginArrowheadType = 71952
    kThickLineArrowheadType = 71953
    kDatum60BlankArrowheadType = 71954
    kDatum60FilledArrowheadType = 71955
    kDatum45BlankArrowheadType = 71956
    kDatum45FilledArrowheadType = 71957


class DraftingStandardEnum(IntEnum):
    """Autodesk Inventor DraftingStandardEnum values (TypeLib verified)."""

    kDefault_DraftingStandard = 9729
    kOther_DraftingStandard = 9730
    kANSI_DraftingStandard = 9731
    kBSI_DraftingStandard = 9732
    kDIN_DraftingStandard = 9733
    kGB_DraftingStandard = 9734
    kISO_DraftingStandard = 9735
    kJIS_DraftingStandard = 9736
    kGOST_DraftingStandard = 9737
    kLegacyBSI_DraftingStandard = 9738
    kLegacyDIN_DraftingStandard = 9739
    kLegacyGB_DraftingStandard = 9740
    kLegacyISO_DraftingStandard = 9741
    kLegacyJIS_DraftingStandard = 9742


class PartsListLevelEnum(IntEnum):
    """Autodesk Inventor PartsListLevelEnum values (TypeLib verified)."""

    kStructured = 46593
    kFirstLevelComponents = 46593
    kPartsOnly = 46594
    kStructuredAllLevels = 46595


class PartsListFileFormatEnum(IntEnum):
    """Autodesk Inventor PartsListFileFormatEnum values for PartsList.Export (TypeLib verified)."""

    kMicrosoftExcel = 48642
    kTextFileTabDelimited = 48646
    kTextFileCommaDelimited = 48647
    kUnicodeTextFileTabDelimited = 48648
    kUnicodeTextFileCommaDelimited = 48649


class TableDirectionEnum(IntEnum):
    """Autodesk Inventor TableDirectionEnum values for PartsList/CustomTable (TypeLib verified)."""

    kTopDownDirection = 46081
    kBottomUpDirection = 46082


class HeadingPlacementEnum(IntEnum):
    """Autodesk Inventor HeadingPlacementEnum values for PartsList/CustomTable (TypeLib verified)."""

    kHeadingAtTop = 46337
    kHeadingAtBottom = 46338
    kNoHeading = 46339


class PropertyTypeEnum(IntEnum):
    """Autodesk Inventor PropertyTypeEnum values for PartsListColumns.Add (TypeLib verified)."""

    kFileProperty = 45569
    kCustomProperty = 45570
    kFilenamePartsListProperty = 45571
    kItemPartsListProperty = 45572
    kMassPartsListProperty = 45573
    kMaterialPartsListProperty = 45574
    kQuantityPartsListProperty = 45575
    kBaseQuantityPartsListProperty = 45576
    kBaseUnitPartsListProperty = 45577
    kItemQuantityPartsListProperty = 45578
    kUnitQuantityPartsListProperty = 45579
    kVolumePartsListProperty = 45580


class NumberingSchemeEnum(IntEnum):
    """Autodesk Inventor NumberingSchemeEnum values for PartsLists.Add and Balloons.Add (TypeLib verified)."""

    kNumericNumbering = 61185
    kLowercaseAlphaNumbering = 61186
    kUppercaseAlphaNumbering = 61187


class BalloonTypeEnum(IntEnum):
    """Autodesk Inventor BalloonTypeEnum values (TypeLib verified)."""

    kCircularWithOneEntryBalloonType = 48129
    kCircularWithTwoEntriesBalloonType = 48130
    kHexagonBalloonType = 48131
    kLinearBalloonType = 48132
    kNoneBalloonType = 48133
    kSketchedSymbolBalloonType = 48134
    kRectangleBalloonType = 48135


class BalloonDirectionEnum(IntEnum):
    """Autodesk Inventor BalloonDirectionEnum values (TypeLib verified)."""

    kTopDirection = 48385
    kBottomDirection = 48386
    kLeftDirection = 48387
    kRightDirection = 48388


class ProjectionTypeEnum(IntEnum):
    """Autodesk Inventor drafting projection angle enum values."""

    kFirstAngleProjection = 41729
    kThirdAngleProjection = 41730


class CameraProjectionTypeEnum(IntEnum):
    """Autodesk Inventor Camera ProjectionTypeEnum values."""

    kOrthographicProjection = 86273
    kPerspectiveProjection = 86274


class UnitsTypeEnum(IntEnum):
    """Autodesk Inventor UnitsTypeEnum values for length, angle, mass, area, volume, text, and bool."""

    kUnitlessUnits = 11265
    kDefaultDisplayLengthUnits = 11266
    kDatabaseLengthUnits = 11267
    kCentimeterLengthUnits = 11268
    kMillimeterLengthUnits = 11269
    kMeterLengthUnits = 11270
    kMicronLengthUnits = 11271
    kInchLengthUnits = 11272
    kFootLengthUnits = 11273
    kDefaultDisplayAngleUnits = 11276
    kDatabaseAngleUnits = 11277
    kRadianAngleUnits = 11278
    kDegreeAngleUnits = 11279
    kDefaultDisplayMassUnits = 11281
    kDatabaseMassUnits = 11282
    kKilogramMassUnits = 11283
    kGramMassUnits = 11284
    kSecondTimeUnits = 11290
    kCelsiusTemperatureUnits = 11296
    kLiterVolumeUnits = 11302
    kPascalPressureUnits = 11308
    kNewtonForceUnits = 11311
    kRPMAngularVelocityUnits = 11321
    kCompositeUnits = 11322
    kTextUnits = 11346
    kBooleanUnits = 11347


class IOMechanismEnum(IntEnum):
    """Autodesk Inventor IOMechanismEnum values for Translator Add-ins."""

    kUnspecifiedIOMechanism = 13057
    kDataDropIOMechanism = 13058
    kFileBrowseIOMechanism = 13059
    kPasteSpecialIOMechanism = 13060
    kDataObjectIOMechanism = 13060


class MediumTypeEnum(IntEnum):
    """Autodesk Inventor MediumTypeEnum values for DataMedium."""

    kFileNameMedium = 56577
    kDataObjectMedium = 56578
    kStreamMedium = 56579
    kStringMedium = 56580


class PrintRangeEnum(IntEnum):
    """Autodesk Inventor PrintRangeEnum values (PDF Sheet_Range option)."""

    kPrintCurrentSheet = 14081
    kPrintAllSheets = 14082
    kPrintSheetRange = 14083


class ApplicationAddInTypeEnum(IntEnum):
    """Autodesk Inventor ApplicationAddInTypeEnum values."""

    kUnknownApplicationAddIn = 1793
    kStandardApplicationAddIn = 1794
    kTranslationApplicationAddIn = 1795
    kPlugInApplicationAddIn = 1796


class CurveTypeEnum(IntEnum):
    """Autodesk Inventor CurveTypeEnum values for 3D B-Rep Edge curves."""

    kUnknownCurve = 5121
    kLineCurve = 5122
    kLineSegmentCurve = 5123
    kCircleCurve = 5124
    kCircularArcCurve = 5125
    kEllipseFullCurve = 5126
    kEllipticalArcCurve = 5127
    kBSplineCurve = 5128
    kPolylineCurve = 5129


class SurfaceTypeEnum(IntEnum):
    """Autodesk Inventor SurfaceTypeEnum values for 3D B-Rep Face surfaces."""

    kUnknownSurface = 5889
    kPlaneSurface = 5890
    kCylinderSurface = 5891
    kEllipticalCylinderSurface = 5892
    kConeSurface = 5893
    kEllipticalConeSurface = 5894
    kTorusSurface = 5895
    kSphereSurface = 5896
    kBSplineSurface = 5897


class ConstraintStatusEnum(IntEnum):
    """Autodesk Inventor ConstraintStatusEnum values for PlanarSketch."""

    kFullyConstrainedConstraintStatus = 51713
    kUnderConstrainedConstraintStatus = 51714
    kOverConstrainedConstraintStatus = 51715
    kUnknownConstraintStatus = 51716


class HealthStatusEnum(IntEnum):
    """Autodesk Inventor HealthStatusEnum values for sketches and features."""

    kUnknownHealth = 11777
    kUpToDateHealth = 11778
    kOutOfDateHealth = 11779
    kDriverLostHealth = 11780
    kInErrorHealth = 11781
    kDeletedHealth = 11782
    kCannotComputeHealth = 11783
    kSuppressedHealth = 11784
    kBeyondStopNodeHealth = 11785
    kInconsistentHealth = 11786
    kRedundantHealth = 11787
    kNewlyAddedHealth = 11788
    kInvalidLimitsHealth = 11789
    kJointDOFLockedHealth = 11790


class SketchGeometricConstraintTypeEnum(IntEnum):
    """Autodesk Inventor SketchGeometricConstraintTypeEnum bitmask values."""

    kCoincident = 1
    kConcentric = 2
    kColinear = 4
    kEqual = 8
    kFix = 16
    kHorizontal = 32
    kParallel = 64
    kPerpendicular = 128
    kSmooth = 256
    kSymmetric = 512
    kTangent = 1024
    kVertical = 2048


class ContainmentEnum(IntEnum):
    """Autodesk Inventor ContainmentEnum values for point-vs-solid/face checks."""

    kUnknownContainment = 30977
    kInsideContainment = 30978
    kOnContainment = 30979
    kOutsideContainment = 30980


class HoleTypeEnum(IntEnum):
    """Autodesk Inventor HoleTypeEnum values (verified against TypeLib)."""

    kDrilledHole = 21505
    kCounterSinkHole = 21506
    kCounterBoreHole = 21507
    kSpotFaceHole = 21508


class HolePlacementTypeEnum(IntEnum):
    """Autodesk Inventor HolePlacementTypeEnum values."""

    kSketchPlacementType = 48897
    kLinearPlacementType = 48898
    kConcentricPlacementType = 48899
    kPointPlacementType = 48900


class ThreadTypeEnum(IntEnum):
    """Autodesk Inventor ThreadTypeEnum values."""

    kStandardThread = 22017
    kTaperedThread = 22018


class ModelDiameterFromThreadEnum(IntEnum):
    """Autodesk Inventor ModelDiameterFromThreadEnum values."""

    kThreadMajorDiameter = 21761
    kThreadMinorDiameter = 21762
    kThreadPitchDiameter = 21763
    kThreadTapDrillDiameter = 21764


class FastenerFitType(IntEnum):
    """Autodesk Inventor FastenerFitType values for clearance holes."""

    kCloseFitType = 84072097
    kLooseFitType = 84072098
    kNormalFitType = 84072099


class ChamferDefinitionTypeEnum(IntEnum):
    """Autodesk Inventor ChamferDefinitionTypeEnum values."""

    kDistance = 26881
    kDistanceAndAngle = 26882
    kTwoDistances = 26883


class FilletTypeEnum(IntEnum):
    """Autodesk Inventor FilletTypeEnum values."""

    kEdgeFillet = 61697
    kFaceFillet = 61698
    kFullRoundFillet = 61699


class ShellDirectionEnum(IntEnum):
    """Autodesk Inventor ShellDirectionEnum values."""

    kInsideShellDirection = 41217
    kOutsideShellDirection = 41218
    kBothSidesShellDirection = 41219


class PatternSpacingTypeEnum(IntEnum):
    """Autodesk Inventor PatternSpacingTypeEnum values for RectangularPatternFeatures."""

    kDefault = 33537
    kFitted = 33538
    kFitToPathLength = 33539


class PatternComputeTypeEnum(IntEnum):
    """Autodesk Inventor PatternComputeTypeEnum values for Pattern and Mirror features."""

    kIdenticalCompute = 47361
    kAdjustToModelCompute = 47362
    kOptimizedCompute = 47363


class PatternOrientationEnum(IntEnum):
    """Autodesk Inventor PatternOrientationEnum values."""

    kIdentical = 33793
    kAdjustToDirection1 = 33794
    kAdjustToDirection2 = 33795


class PatternPositioningMethodEnum(IntEnum):
    """Autodesk Inventor PatternPositioningMethodEnum values for CircularPatternFeatureDefinition."""

    kFittedPositioningMethod = 113409
    kIncrementalPositioningMethod = 113410


class DimensionOrientationEnum(IntEnum):
    """Autodesk Inventor DimensionOrientationEnum values for sketch linear dimensions."""

    kHorizontalDim = 19201
    kVerticalDim = 19202
    kAlignedDim = 19203


class SplineFitMethodEnum(IntEnum):
    """Autodesk Inventor SplineFitMethodEnum values for SketchSplines.Add."""

    kSmoothSplineFit = 26369
    kSweetSplineFit = 26370
    kACADSplineFit = 26371


class RibFeatureExtentEnum(IntEnum):
    """Autodesk Inventor RibFeatureExtentEnum values."""

    kFiniteRibExtent = 93697
    kToNextRibExtent = 93698


class RibThicknessPlaneEnum(IntEnum):
    """Autodesk Inventor RibThicknessPlaneEnum values."""

    kRibThicknessAtSketchPlane = 93953
    kRibThicknessAtRoot = 93954


class MassPropertiesAccuracyEnum(IntEnum):
    """Autodesk Inventor MassPropertiesAccuracyEnum values (TypeLib verified)."""

    k_Low = 24577
    k_Medium = 24578
    k_High = 24579
    k_VeryHigh = 24580
    k_None = 24581


class InferredTypeEnum(IntEnum):
    """Autodesk Inventor InferredTypeEnum values for MeasureTools.GetMinimumDistance."""

    kNoInference = 24833
    kInferredLine = 24834
    kInferredPoint = 24835


class MeasureTypeEnum(IntEnum):
    """Autodesk Inventor MeasureTypeEnum values."""

    kDistanceMeasure = 72705
    kAngleMeasure = 72706


class ParameterTypeEnum(IntEnum):
    """Autodesk Inventor ParameterTypeEnum values (TypeLib verified)."""

    kModelParameter = 11521
    kReferenceParameter = 11522
    kTableParameter = 11523
    kUserParameter = 11524
    kDerivedParameter = 11525


class ToleranceTypeEnum(IntEnum):
    """Autodesk Inventor ToleranceTypeEnum values (TypeLib verified)."""

    kDefaultTolerance = 31233
    kOverrideTolerance = 31234
    kSymmetricTolerance = 31235
    kDeviationTolerance = 31236
    kLimitsStackedTolerance = 31237
    kLimitLinearTolerance = 31238
    kMaxTolerance = 31239
    kMinTolerance = 31240
    kLimitsFitsStackedTolerance = 31241
    kLimitsFitsLinearTolerance = 31242
    kLimitsFitsShowSizeTolerance = 31243
    kLimitsFitsShowTolerance = 31244
    kBasicTolerance = 31245
    kReferenceTolerance = 31246


class ModelValueTypeEnum(IntEnum):
    """Autodesk Inventor ModelValueTypeEnum values."""

    kNominalValue = 31489
    kLowerValue = 31490
    kUpperValue = 31491
    kMedianValue = 31492


class LevelOfDetailEnum(IntEnum):
    """Autodesk Inventor LevelOfDetailEnum values (Major 25 RepresentationsManager)."""

    kMasterLevelOfDetail = 56065
    kAllComponentsSuppressedLevelOfDetail = 56066
    kAllPartsSuppressedLevelOfDetail = 56067
    kAllContentSuppressedLevelOfDetail = 56068
    kSandboxLevelOfDetail = 56069
    kTransientLevelOfDetail = 56070
    kSubstituteLevelOfDetail = 56071
    kCustomLevelOfDetail = 56072
    kLastActiveLevelOfDetail = 56073


class DesignViewTypeEnum(IntEnum):
    """Autodesk Inventor DesignViewTypeEnum values."""

    kMasterDesignViewType = 57345
    kPrivateDesignViewType = 57346
    kPublicDesignViewType = 57347
    kTransientDesignViewType = 57348
    kAllVisibleDesignViewType = 57349
    kNothingVisibleDesignViewType = 57350
    kLastActiveDesignViewType = 57351


class AssetTypeEnum(IntEnum):
    """Autodesk Inventor AssetTypeEnum values (TypeLib verified)."""

    kAssetTypeAppearance = 99073
    kAssetTypeMaterial = 99074
    kAssetTypePhysicalProperties = 99075
    kAssetTypeUnknown = 99076


class AssetValueTypeEnum(IntEnum):
    """Autodesk Inventor AssetValueTypeEnum values (TypeLib verified)."""

    kAssetValueTypeBoolean = 99329
    kAssetValueTypeInteger = 99330
    kAssetValueTypeChoice = 99331
    kAssetValueTypeFloat = 99332
    kAssetValueTypeString = 99333
    kAssetValueTypeFilename = 99334
    kAssetValueTypeColor = 99335
    kAssetValueTypeTextureType = 99336
    kAssetValueTypeReference = 99337
    kAssetValueUnknownType = 99338


class AppearanceSourceTypeEnum(IntEnum):
    """Autodesk Inventor AppearanceSourceTypeEnum values (TypeLib verified)."""

    kOverrideAppearance = 100609
    kFeatureAppearance = 100610
    kBodyAppearance = 100611
    kPartAppearance = 100612
    kWeldsAppearance = 100613
    kMaterialAppearance = 100614
    kComponentOccurrenceAppearance = 100615
    kDefaultAppearance = 100616
    kMeshFeatureAppearance = 100617


class ColorSourceTypeEnum(IntEnum):
    """Autodesk Inventor ColorSourceTypeEnum values."""

    kOverrideColorSource = 79105
    kAutomaticColorSource = 79106
    kLayerColorSource = 79107
    kSheetColorSource = 79108


# ---------------------------------------------------------------------------
# Phase 3A Assembly & Sheet Metal Enums (Inventor 2021 Major 25 TypeLib verified)
# ---------------------------------------------------------------------------


class BOMStructureEnum(IntEnum):
    """Autodesk Inventor BOMStructureEnum values (TypeLib verified)."""

    kDefaultBOMStructure = 51969
    kNormalBOMStructure = 51970
    kPhantomBOMStructure = 51971
    kReferenceBOMStructure = 51972
    kPurchasedBOMStructure = 51973
    kInseparableBOMStructure = 51974
    kVariesBOMStructure = 51975


class BOMViewTypeEnum(IntEnum):
    """Autodesk Inventor BOMViewTypeEnum values (TypeLib verified)."""

    kModelDataBOMViewType = 62465
    kStructuredBOMViewType = 62466
    kPartsOnlyBOMViewType = 62467


class BOMQuantityTypeEnum(IntEnum):
    """Autodesk Inventor BOMQuantityTypeEnum values (TypeLib verified)."""

    kEachBOMQuantity = 52225
    kParameterBOMQuantity = 52226


class FileFormatEnum(IntEnum):
    """Autodesk Inventor FileFormatEnum values for BOMView.Export (TypeLib verified)."""

    kMicrosoftExcelFormat = 74498
    kTextFileTabDelimitedFormat = 74501
    kTextFileCommaDelimitedFormat = 74502
    kUnicodeTextFileTabDelimitedFormat = 74503
    kUnicodeTextFileCommaDelimitedFormat = 74504


class MateConstraintSolutionTypeEnum(IntEnum):
    """Autodesk Inventor MateConstraintSolutionTypeEnum values for AddMateConstraint2 (TypeLib verified)."""

    kOpposedSolutionType = 115457
    kAlignedSolutionType = 115458
    kUndirectedSolutionType = 115459
    kNoSolutionType = 115460


class AngleConstraintSolutionTypeEnum(IntEnum):
    """Autodesk Inventor AngleConstraintSolutionTypeEnum values for AddAngleConstraint (TypeLib verified)."""

    kDirectedSolution = 78593
    kUndirectedSolution = 78594
    kReferenceVectorSolution = 78595


class OccurrenceDOFStateEnum(IntEnum):
    """Autodesk Inventor OccurrenceDOFStateEnum values (TypeLib verified)."""

    kCanRetainDegreeOfFreedom = 78081
    kCanIgnoreDegreeOfFreedom = 78082
    kNoDegreeOfFreedomState = 78083


class BendPositionEnum(IntEnum):
    """Autodesk Inventor BendPositionEnum values for FlangeDefinition.BendPosition (TypeLib verified)."""

    kBendPositionOutsideBaseFace = 75009
    kBendPositionAdjacentFace = 75010
    kBendPositionInsideBendFace = 75011
    kBendPositionTangentToSideFace = 75012
    kBendPositionInnerEdgeOffset = 75013
    kBendPositionOuterEdgeOffset = 75014
    kBendPositionInsideReferencePlane = 75015
    kBendPositionOutsideReferencePlane = 75016


class BendReliefShapeEnum(IntEnum):
    """Autodesk Inventor BendReliefShapeEnum values for SheetMetalStyle.BendReliefShape (TypeLib verified)."""

    kStraightBendReliefShape = 27905
    kRoundBendReliefShape = 27906
    kDefaultBendReliefShape = 27907
    kTearBendReliefShape = 27908


class BendTransitionEnum(IntEnum):
    """Autodesk Inventor BendTransitionEnum values (TypeLib verified)."""

    kNoBendTransition = 28161
    kIntersectionBendTransition = 28162
    kStraightLineBendTransition = 28163
    kArcBendTransition = 28164
    kDefaultBendTransition = 28165
    kTrimToBendBendTransition = 28166


class CornerReliefShapeEnum(IntEnum):
    """Autodesk Inventor CornerReliefShapeEnum values for SheetMetalStyle (TypeLib verified)."""

    kRoundCornerReliefShape = 28417
    kSquareCornerReliefShape = 28418
    kTearCornerReliefShape = 28419
    kTrimToBendReliefShape = 28420
    kLinearWeldReliefShape = 28421
    kDefaultCornerReliefShape = 28422
    kArcWeldCornerReliefShape = 28425
    kNoReplacementCornerReliefShape = 28426
    kIntersectionCornerReliefShape = 28427
    kFullRoundCornerReliefShape = 28428
    kRoundWithRadiusCornerReliefShape = 28429
    kLaserWeldReliefShape = 28430


class CornerTypeEnum(IntEnum):
    """Autodesk Inventor CornerTypeEnum values for CornerDefinition.CornerType (TypeLib verified)."""

    kCornerOverlap = 76033
    kCornerNoOverlap = 76034
    kCornerReverseOverlap = 76035


class CornerDefinitionTypeEnum(IntEnum):
    """Autodesk Inventor CornerDefinitionTypeEnum values (TypeLib verified)."""

    kCornerMaxDistance = 79105
    kCornerFaceEdgeDistance = 79106


class HeightDatumTypeEnum(IntEnum):
    """Autodesk Inventor HeightDatumTypeEnum values for FlangeDefinition.SetDistanceHeightExtent (TypeLib verified)."""

    kHeightDatumOuter = 75521
    kHeightDatumInner = 75522
    kHeightDatumTangent = 75523
    kHeightDatumOuterOrtho = 75524
    kHeightDatumInnerOrtho = 75525


class HemTypeEnum(IntEnum):
    """Autodesk Inventor HemTypeEnum values for HemDefinition (TypeLib verified)."""

    kSingleHemType = 75265
    kTeardropHemType = 75266
    kRolledHemType = 75267
    kDoubleHemType = 75268


class BendLocationEnum(IntEnum):
    """Autodesk Inventor BendLocationEnum values for FoldDefinition (TypeLib verified)."""

    kCenterlineOfBend = 75777
    kStartOfBend = 75778
    kEndOfBend = 75779


class BendAngleTypeEnum(IntEnum):
    """Autodesk Inventor BendAngleTypeEnum values (TypeLib verified)."""

    kBendingAngleType = 81665
    kOpenAngleType = 81666
    kDefaultAngleType = 81667


class DoubleBendTypeEnum(IntEnum):
    """Autodesk Inventor DoubleBendTypeEnum values for BendDefinition (TypeLib verified)."""

    kDoubleBendFixedEdges = 74753
    kDoubleBend45Degree = 74754
    kDoubleBend90Degree = 74755
    kDoubleBendFullRadius = 74756
    kDoubleBendSingle = 74757
    kDoubleBendNoBend = 74758


class UnfoldMethodTypeEnum(IntEnum):
    """Autodesk Inventor UnfoldMethodTypeEnum values for UnfoldMethod (TypeLib verified)."""

    kLinearUnfoldMethod = 28673
    kBendTableUnfoldMethod = 28674
    kCustomEquationUnfoldMethod = 28675


class FlatPatternEdgeTypeEnum(IntEnum):
    """Autodesk Inventor FlatPatternEdgeTypeEnum values for FlatPattern.GetEdgesOfType (TypeLib verified)."""

    kTangentFlatPatternEdge = 64001
    kBendUpFlatPatternEdge = 64004
    kBendDownFlatPatternEdge = 64005


class FlatPatternFaceTypeEnum(IntEnum):
    """Autodesk Inventor FlatPatternFaceTypeEnum values (TypeLib verified)."""

    kFlatPatternUnknownFace = 106753
    kFlatPatternFrontFace = 106754
    kFlatPatternBackFace = 106755
    kFlatPatternDetailFace = 106756


class SheetMetalPropertyEnum(IntEnum):
    """Autodesk Inventor SheetMetalPropertyEnum values (TypeLib verified)."""

    kSheetMetalFlatPatternLength = 78849
    kSheetMetalFlatPatternWidth = 78850
    kSheetMetalFlatPatternArea = 78851


# ---------------------------------------------------------------------------
# Phase 3B-1 Delivery, Reference, Weldment & GD&T Style Enums (TypeLib verified)
# ---------------------------------------------------------------------------


class ReferenceStatusEnum(IntEnum):
    """Autodesk Inventor ReferenceStatusEnum values for ReferencedFileDescriptor (TypeLib verified)."""

    kUnknownReference = 49665
    kUpToDateReference = 49666
    kOutOfDateReference = 49667
    kMissingReference = 49668
    kReplacedReference = 49669


class FileTypeEnum(IntEnum):
    """Autodesk Inventor FileTypeEnum values for FileDescriptor.ReferencedFileType (TypeLib verified)."""

    kUnknownFileType = 56321
    kPartFileType = 56322
    kAssemblyFileType = 56323
    kDrawingFileType = 56324
    kPresentationFileType = 56325
    kDesignElementFileType = 56326
    kForeignFileType = 56327
    kAssociativeCADFileType = 56328


class FileOwnershipEnum(IntEnum):
    """Autodesk Inventor FileOwnershipEnum values (TypeLib verified)."""

    kNoOwnership = 68609
    kSaveOwnership = 68610
    kExclusiveOwnership = 68611


class WeldmentFeatureGroupEnum(IntEnum):
    """Autodesk Inventor WeldmentFeatureGroupEnum values (TypeLib verified)."""

    kAssemblyFeatureGroup = 35073
    kPreperationsFeatureGroup = 35074
    kPreparationsFeatureGroup = 35074
    kWeldsFeatureGroup = 35075
    kMachiningFeatureGroup = 35076


class WeldmentStateEnum(IntEnum):
    """Autodesk Inventor WeldmentStateEnum values (TypeLib verified)."""

    kAssemblyWeldmentState = 80897
    kMachiningWeldmentState = 80898
    kWeldsWeldmentState = 80899
    kPreparationsWeldmentState = 80900


class SweepTypeEnum(IntEnum):
    """Autodesk Inventor SweepTypeEnum values for SweepFeatures.CreateSweepDefinition (TypeLib verified)."""

    kPathSweepType = 104449
    kPathAndGuidRailSweepType = 104450
    kPathAndGuidSurfaceSweepType = 104451
    kPathAndSectionTwistSweepType = 104452


class SweepDefinitionTypeEnum(IntEnum):
    """Autodesk Inventor SweepDefinitionTypeEnum values (TypeLib verified)."""

    kPathSweepDef = 59137
    kPathAndGuideRailSweepDef = 59138
    kPathAndGuideSurfaceSweepDef = 59139
    kPathAndSectionTwistsSweepDef = 59140


class SweepProfileOrientationEnum(IntEnum):
    """Autodesk Inventor SweepProfileOrientationEnum values (TypeLib verified)."""

    kNormalToPath = 59649
    kParallelToOriginalProfile = 59650
    kAlignToVector = 59651


class SweepProfileScalingEnum(IntEnum):
    """Autodesk Inventor SweepProfileScalingEnum values (TypeLib verified)."""

    kXYProfileScaling = 59393
    kXProfileScaling = 59394
    kNoProfileScaling = 59395


class LineTypeEnum(IntEnum):
    """Autodesk Inventor LineTypeEnum values for LeaderStyle and DimensionStyle (TypeLib verified)."""

    kContinuousLineType = 37633
    kDashedLineType = 37634
    kLongDashedDoubleDottedLineType = 37635
    kDottedLineType = 37636
    kDoubleDashedChainLineType = 37637
    kDashDottedLineType = 37638
    kDoubleDashDoubleDottedLineType = 37639
    kDoubleDashedTripleDottedLineType = 37640
    kDashedHiddenLineType = 37641
    kLongDashDottedLineType = 37642
    kLongDashTripleDottedLineType = 37643
    kChainLineType = 37644
    kDashedDoubleDottedLineType = 37645
    kDoubleDashedDottedLineType = 37646
    kDashedTripleDottedLineType = 37647
    kDefaultLineType = 37648
    kCustomLineType = 37649


class FeatureControlFrameAdditionalSymbolsEnum(IntEnum):
    """Autodesk Inventor FeatureControlFrameAdditionalSymbolsEnum values (TypeLib verified)."""

    kTOver2 = 107009
    kDegree = 107010
    kPlusMinus = 107011
    kSection = 107012
    kOpeningQuote = 107013
    kClosingQuote = 107014
    kNumero = 107015
    kSlopeLeft = 107016
    kSlopeRight = 107017
    kTaperLeft = 107018
    kTaperRight = 107019
    kCommonZone = 107020
    kMinorDiameter = 107021
    kMajorDiameter = 107022
    kPitchDiameter = 107023
    kLineElement = 107024
    kNotConvex = 107025
    kUnequallyDisposedToleranceZone = 107026
    kAnyCrossSection = 107027
    kAnyLongitudinalSection = 107028
    kContactingFeature = 107029
    kVariableDistance = 107030
    kPointSymbol = 107031
    kStraightLine = 107032
    kPlaneSymbol = 107033
    kOrientationConstraintOnly = 107034
    kTwoPointSize = 107035
    kLocalSizeDefinedByASphere = 107036
    kLeastSquaresAssociationCriterion = 107037
    kMaximumInscribedAssociationCriterion = 107038
    kMinimumCircumscribedAssociationCriterion = 107039
    kCircumferenceDiameter = 107040
    kAreaDiameter = 107041
    kVolumeDiameter = 107042
    kMaximumSize = 107043
    kMinimumSize = 107044
    kAverageSize = 107045
    kMedianSize = 107046
    kMidRangeSize = 107047
    kRangeOfSizes = 107048


class HelixEndTypeEnum(IntEnum):
    """Autodesk Inventor HelixEndTypeEnum values for helical coils (TypeLib verified)."""

    kNaturalEndType = 115969
    kFlatEndType = 115970


class ImportUnitsTypeEnum(IntEnum):
    """Autodesk Inventor ImportUnitsTypeEnum values for ImportedGenericComponentDefinition (TypeLib verified)."""

    kSourceUnitsType = 110081
    kInchUnitsType = 110082
    kFootUnitsType = 110083
    kCentimeterUnitsType = 110084
    kMillimeterUnitsType = 110085
    kMeterUnitsType = 110086
    kMicronUnitsType = 110087


class ImportedAssemblyOrganizationTypeEnum(IntEnum):
    """Autodesk Inventor ImportedAssemblyOrganizationTypeEnum values (TypeLib verified)."""

    kImportedAsAssembly = 108545
    kImportedAsMultibodyPart = 108546
    kImportedAsCompositeFeaturePart = 108547


class ImportedSurfaceOrganizationTypeEnum(IntEnum):
    """Autodesk Inventor ImportedSurfaceOrganizationTypeEnum values (TypeLib verified)."""

    kImportedAsSurfaceBodies = 108801
    kImportedAsCompositeFeatures = 108802
    kImportedAsSingleCompositeFeature = 108803
    kImportedAsStitchedComposites = 108804


class ImportedModelGeometryTypeEnum(IntEnum):
    """Autodesk Inventor ImportedModelGeometryTypeEnum bitmask values (TypeLib verified)."""

    kSolidsModelGeometryType = 1
    kSurfacesModelGeometryType = 2
    kMeshesModelGeometryType = 4
    kWiresModelGeometryType = 8


class ImportedWorkGeometryTypeEnum(IntEnum):
    """Autodesk Inventor ImportedWorkGeometryTypeEnum bitmask values (TypeLib verified)."""

    kWorkPlanesWorkGeometryType = 1
    kWorkPointsWorkGeometryType = 2
    kWorkAxesWorkGeometryType = 4


class ImportedModelEntityStatusEnum(IntEnum):
    """Autodesk Inventor ImportedModelEntityStatusEnum values (TypeLib verified)."""

    kIncludedStatus = 109569
    kExcludedStatus = 109570
    kImportedAsIndividualSurfacesStatus = 109571


class MeshFeaturesVisibilityEnum(IntEnum):
    """Autodesk Inventor MeshFeaturesVisibilityEnum values (TypeLib verified)."""

    kAllMeshFeaturesVisible = 111105
    kNoMeshFeaturesVisible = 111106
    kSomeMeshFeaturesVisible = 111107


class MeshEdgesVisibilityEnum(IntEnum):
    """Autodesk Inventor MeshEdgesVisibilityEnum values (TypeLib verified)."""

    kAllMeshEdgesVisible = 111361
    kNoMeshEdgesVisible = 111362
    kSomeMeshEdgesVisible = 111363


class MeshFeaturesSuppressionEnum(IntEnum):
    """Autodesk Inventor MeshFeaturesSuppressionEnum values (TypeLib verified)."""

    kAllMeshFeaturesSuppressed = 111617
    kNoMeshFeaturesSuppressed = 111618
    kSomeMeshFeaturesSuppressed = 111619


class DriveTypeEnum(IntEnum):
    """Autodesk Inventor DriveTypeEnum values for AssemblyConstraint.DriveSettings (TypeLib verified)."""

    kDriveAngleType = 100865
    kDriveLinearPositionType = 100866
    kDriveOffsetType = 100867
    kDriveAngularPositionType = 100868


class IncrementTypeEnum(IntEnum):
    """Autodesk Inventor IncrementTypeEnum values for DriveSettings.SetIncrement (TypeLib verified)."""

    kAmountOfValueIncrement = 102913
    kNumberOfStepsIncrement = 102914


class ConstraintIncrementTypeEnum(IntEnum):
    """Autodesk Inventor ConstraintIncrementTypeEnum values (TypeLib verified)."""

    kIncrementAsAmountOfValue = 94465
    kIncrementAsNumberOfSteps = 94466


class DSDOFImposedMotionTypeEnum(IntEnum):
    """Autodesk Inventor DSDOFImposedMotionTypeEnum values for Dynamic Simulation DOFs (TypeLib verified)."""

    kPositionImposeMotion = 96513
    kVelocityImposeMotion = 96514
    kAccelerationImposeMotion = 96515
    kNoImposeMotion = 96516


class DSDegreeOfFreedomTypeEnum(IntEnum):
    """Autodesk Inventor DSDegreeOfFreedomTypeEnum values for Dynamic Simulation DOFs (TypeLib verified)."""

    kRotationDegreeOfFreedomType = 98049
    kTranslationDegreeOfFreedomType = 98050


class ObjectTypeEnum(IntEnum):
    """Verified subset of Autodesk Inventor ObjectTypeEnum values for B-Rep, Sketch & Part Features."""

    # B-Rep topology & transient collections
    kEdgeCollectionObject = 28928
    kFaceCollectionObject = 40704
    kSurfaceBodyObject = 67118896
    kFaceObject = 67119408
    kEdgeObject = 67120176
    kVertexObject = 67120432

    # Work geometry
    kWorkPlaneObject = 83887616
    kWorkAxisObject = 83891200
    kWorkPointObject = 83893504

    # Sketches & sketch entities
    kPlanarSketchObject = 83924736
    kSketch3DObject = 83936256
    kSketchLineObject = 83896064
    kSketchPointObject = 83896576
    kSketchArcObject = 83898880
    kSketchSplineObject = 83899136
    kSketchEllipseObject = 83899392
    kSketchCircleObject = 83899648
    kSketchEllipticalArcObject = 83904768
    kSketchOffsetSplineObject = 83962624
    kSketchFixedSplineObject = 83963904
    kSketchControlPointSplineObject = 84017920

    # Sketch geometric constraints
    kCoincidentConstraintObject = 83900160
    kCollinearConstraintObject = 83900416
    kConcentricConstraintObject = 83900672
    kSplineFitPointConstraintObject = 83900928
    kOffsetConstraintObject = 83901184
    kEqualLengthConstraintObject = 83901440
    kEqualRadiusConstraintObject = 83901696
    kGroundConstraintObject = 83901952
    kHorizontalConstraintObject = 83902208
    kHorizontalAlignConstraintObject = 83902464
    kMidpointConstraintObject = 83902720
    kParallelConstraintObject = 83902976
    kPerpendicularConstraintObject = 83903232
    kSymmetryConstraintObject = 83903488
    kTangentSketchConstraintObject = 83903744
    kVerticalConstraintObject = 83904000
    kVerticalAlignConstraintObject = 83904256
    kPatternConstraintObject = 83905024
    kSmoothConstraintObject = 83973376

    # Sketch dimension constraints
    kOffsetDimConstraintObject = 83905536
    kTwoPointDistanceDimConstraintObject = 83905792
    kTwoLineAngleDimConstraintObject = 83906048
    kThreePointAngleDimConstraintObject = 83906304
    kDiameterDimConstraintObject = 83906560
    kRadiusDimConstraintObject = 83906816
    kTangentDistanceDimConstraintObject = 83907072
    kEllipseRadiusDimConstraintObject = 83924224
    kArcLengthDimConstraintObject = 84014336

    # Part modeling features & definitions
    kChamferFeatureObject = 83909120
    kCircularPatternFeatureObject = 83909632
    kExtrudeFeatureObject = 83910656
    kFilletFeatureObject = 83911680
    kHoleFeatureObject = 83912192
    kMirrorFeatureObject = 83913216
    kRectangularPatternFeatureObject = 83913728
    kRevolveFeatureObject = 83914240
    kRibFeatureObject = 83914752
    kShellFeatureObject = 83915264
    kHoleTapInfoObject = 83920384
    kSketchHolePlacementDefinitionObject = 83966720
    kExtrudeDefinitionObject = 84014080
    kRectangularPatternFeatureDefinitionObject = 84058624
    kCircularPatternFeatureDefinitionObject = 84058880
    kMirrorFeatureDefinitionObject = 84059136

    # Metrology, iProperties, Parameters, Representations, and Assets (Phase 1B-2a)
    kPropertySetsObject = 50338304
    kPropertySetObject = 50338560
    kPropertyObject = 50339072
    kParametersObject = 50347008
    kModelParametersObject = 50347264
    kReferenceParametersObject = 50347520
    kUserParametersObject = 50347776
    kModelParameterObject = 50348544
    kReferenceParameterObject = 50348800
    kUserParameterObject = 50349056
    kTableParameterObject = 50349312
    kMassPropertiesObject = 50366208
    kToleranceObject = 50377984
    kColorObject = 50383104
    kMeasureToolsObject = 50413568
    kAssetLibrariesObject = 50447616
    kAssetLibraryObject = 50447872
    kAssetsObject = 50448128
    kAssetObject = 50448640
    kMaterialAssetObject = 50448896
    kAssetValueObject = 50449664
    kChoiceAssetValueObject = 50449920
    kFloatAssetValueObject = 50450176
    kIntegerAssetValueObject = 50450432
    kBooleanAssetValueObject = 50450944
    kColorAssetValueObject = 50451200
    kTextureAssetValueObject = 50451456
    kStringAssetValueObject = 50451712
    kComponentOccurrenceObject = 67113776
    kInterferenceResultsObject = 100668160
    kInterferenceResultObject = 100668416
    kRepresentationsManagerObject = 100678400
    kDesignViewRepresentationsObject = 100679168
    kDesignViewRepresentationObject = 100679424
    kLevelOfDetailRepresentationsObject = 100679680
    kLevelOfDetailRepresentationObject = 100679936

    # View, Camera, and Translator Add-in objects (Phase 1B-2b, TypeLib verified)
    kViewObject = 50332672
    kCameraObject = 50345472
    kTranslatorAddInObject = 50343936

    # Drawing GD&T, Surface Texture, LeaderNote, PartsList, Balloon & Dimension objects (Phase 2B, TypeLib verified)
    kPartsListsObject = 117443840
    kPartsListObject = 117444096
    kPartsListColumnsObject = 117444352
    kPartsListColumnObject = 117444608
    kPartsListRowsObject = 117444864
    kPartsListRowObject = 117445120
    kPartsListCellObject = 117445376
    kDrawingDimensionsObject = 117454592
    kDrawingDimensionObject = 117454848
    kGeneralDimensionsObject = 117455104
    kGeneralDimensionObject = 117456896
    kBalloonsObject = 117462784
    kBalloonObject = 117463040
    kBalloonValueSetsObject = 117463552
    kBalloonValueSetObject = 117463808
    kLeaderNotesObject = 117472768
    kLeaderNoteObject = 117473024
    kLinearGeneralDimensionObject = 117474560
    kAngularGeneralDimensionObject = 117474816
    kRadiusGeneralDimensionObject = 117475072
    kDiameterGeneralDimensionObject = 117475328
    kFeatureControlFramesObject = 117482752
    kFeatureControlFrameObject = 117483008
    kFeatureControlFrameRowsObject = 117483264
    kFeatureControlFrameRowObject = 117483520
    kSurfaceTextureSymbolsObject = 117483776
    kSurfaceTextureSymbolObject = 117484032
    kHoleThreadNotesObject = 117491456
    kHoleThreadNoteObject = 117491712
    kSurfaceTextureSymbolDefinitionObject = 117496832
    kSurfaceTextureISODefinitionObject = 117498368

    # Assembly occurrences, constraints & BOM objects (Phase 3A, TypeLib verified)
    kComponentOccurrencesObject = 67114544
    kComponentOccurrenceProxyObject = 67113888
    kAssemblyConstraintsObject = 100664320
    kAngleConstraintObject = 100665088
    kInsertConstraintObject = 100665344
    kTangentConstraintObject = 100665600
    kMateConstraintObject = 100665856
    kTransitionalConstraintObject = 100666112
    kFlushConstraintObject = 100666368
    kRotateRotateConstraintObject = 100666624
    kRotateTranslateConstraintObject = 100666880
    kTranslateTranslateConstraintObject = 100667136
    kAssemblySymmetryConstraintObject = 100707840
    kBOMObject = 100673792
    kBOMViewsObject = 100674048
    kBOMViewObject = 100674304
    kBOMRowObject = 100674816
    kBOMRowsEnumeratorObject = 100681984

    # Sheet Metal component definition, features, styles & flat pattern (Phase 3A, TypeLib verified)
    kSheetMetalComponentDefinitionObject = 150995200
    kSheetMetalFeaturesObject = 150995456
    kSheetMetalStylesObject = 150995712
    kSheetMetalStyleObject = 150995968
    kUnfoldMethodsObject = 150996224
    kUnfoldMethodObject = 150996480
    kCornerFeaturesObject = 150996736
    kCornerFeatureObject = 150996992
    kBendFeaturesObject = 150997248
    kBendFeatureObject = 150997504
    kCutFeaturesObject = 150997760
    kCutFeatureObject = 150998016
    kHemFeaturesObject = 150998272
    kHemFeatureObject = 150998528
    kFoldFeaturesObject = 150998784
    kFoldFeatureObject = 150999296
    kCornerRoundFeaturesObject = 150999552
    kCornerRoundFeatureObject = 150999808
    kCornerChamferFeaturesObject = 151000064
    kCornerChamferFeatureObject = 151000320
    kFaceFeaturesObject = 151000576
    kFaceFeatureObject = 151000832
    kFlangeFeaturesObject = 151001088
    kFlangeFeatureObject = 151001344
    kContourFlangeFeaturesObject = 151001600
    kContourFlangeFeatureObject = 151001856
    kPunchToolFeaturesObject = 151002112
    kPunchToolFeatureObject = 151002368
    kFlatPatternObject = 151002624
    kFlatBendResultsObject = 151005696
    kFlatBendResultObject = 151005952
    kLoftedFlangeFeatureObject = 151015680
    kUnfoldFeatureObject = 151016448
    kRefoldFeatureObject = 151017216
    kRipFeatureObject = 151020032

    # File descriptors, Weldments, Sweeps & GD&T styles (Phase 3B-1, TypeLib verified)
    kReferencedFileDescriptorObject = 50337536
    kReferencedFileDescriptorsObject = 50337792
    kFileDescriptorsEnumeratorObject = 50407424
    kFileDescriptorObject = 50407680
    kSweepFeatureObject = 83916288
    kSweepFeaturesObject = 83916544
    kSweepDefinitionObject = 83973632
    kPathSweepDefObject = 83973888
    kWeldsComponentDefinitionObject = 100670208
    kWeldsObject = 100671744
    kWeldBeadsObject = 100672000
    kCosmeticWeldsObject = 100672256
    kWeldObject = 100672512
    kWeldBeadObject = 100672768
    kCosmeticWeldObject = 100673024
    kWeldmentComponentDefinitionObject = 100673280
    kMachiningObject = 100698880
    kPreparationsObject = 100699136
    kCosmeticWeldDefinitionObject = 100708352
    kDrawingStandardStyleObject = 117454080
    kLeaderStyleObject = 117480448
    kFeatureControlFrameStyleObject = 117481472

    # Coil features, Mesh references, Imported components & Kinematic motion (Phase 3B-2, TypeLib verified)
    kCoilFeatureObject = 83910144
    kCoilFeaturesObject = 83910400
    kPitchAndRevolutionCoilExtentObject = 83931392
    kRevolutionAndHeightCoilExtentObject = 83931648
    kPitchAndHeightCoilExtentObject = 83931904
    kSpiralCoilExtentObject = 83932160
    kImportedComponentObject = 84046592
    kImportedComponentsObject = 84046848
    kImportedComponentDefinitionObject = 84047104
    kImportedGenericComponentDefinitionObject = 84047872
    kImportedGenericComponentObject = 84049664
    kMeshFeatureObject = 84052480
    kMeshFeatureSetObject = 84052736
    kMeshFeatureSetsObject = 84052992
    kMeshFeatureEntityObject = 84053248
    kMeshFeatureEntitiesEnumeratorObject = 84053504
    kPositionalRepresentationsObject = 100678656
    kPositionalRepresentationObject = 100678912
    kConstraintLimitsObject = 100699904
    kDriveConstraintSettingsObject = 100700160
    kDynamicSimulationObject = 100700416
    kSimulationManagerObject = 100701440
    kDynamicSimulationsObject = 100701696
    kDriveSettingsObject = 100706816


# Top-level aliases for convenient direct imports
PartFeatureExtentEnum = ExtentTypeEnum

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

kDrilledHole = int(HoleTypeEnum.kDrilledHole)
kCounterSinkHole = int(HoleTypeEnum.kCounterSinkHole)
kCounterBoreHole = int(HoleTypeEnum.kCounterBoreHole)
kSpotFaceHole = int(HoleTypeEnum.kSpotFaceHole)

kInsideShellDirection = int(ShellDirectionEnum.kInsideShellDirection)
kOutsideShellDirection = int(ShellDirectionEnum.kOutsideShellDirection)
kBothSidesShellDirection = int(ShellDirectionEnum.kBothSidesShellDirection)

kIdenticalCompute = int(PatternComputeTypeEnum.kIdenticalCompute)
kAdjustToModelCompute = int(PatternComputeTypeEnum.kAdjustToModelCompute)
kOptimizedCompute = int(PatternComputeTypeEnum.kOptimizedCompute)

kFirstAngleProjection = int(ProjectionTypeEnum.kFirstAngleProjection)
kThirdAngleProjection = int(ProjectionTypeEnum.kThirdAngleProjection)

kFullyConstrainedConstraintStatus = int(ConstraintStatusEnum.kFullyConstrainedConstraintStatus)
kUnderConstrainedConstraintStatus = int(ConstraintStatusEnum.kUnderConstrainedConstraintStatus)
kOverConstrainedConstraintStatus = int(ConstraintStatusEnum.kOverConstrainedConstraintStatus)
kUnknownConstraintStatus = int(ConstraintStatusEnum.kUnknownConstraintStatus)

kUpToDateHealth = int(HealthStatusEnum.kUpToDateHealth)
kInErrorHealth = int(HealthStatusEnum.kInErrorHealth)

# Verified Autodesk Inventor Translator Add-in CLSIDs
# (Verified directly against installed Inventor 2021 *.addin manifests)
STEP_TRANSLATOR_CLSID = "{90AF7F40-0C01-11D5-8E83-0010B541CD80}"
STL_TRANSLATOR_CLSID = "{533E9A98-FC3B-11D4-8E7E-0010B541CD80}"
IGES_TRANSLATOR_CLSID = "{90AF7F44-0C01-11D5-8E83-0010B541CD80}"
SAT_TRANSLATOR_CLSID = "{89162634-02B6-11D5-8E80-0010B541CD80}"
OBJ_TRANSLATOR_CLSID = "{F539FB09-FC01-4260-A429-1818B14D6BAC}"
PDF_TRANSLATOR_CLSID = "{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}"
DWG_TRANSLATOR_CLSID = "{C24E3AC2-122E-11D5-8E91-0010B541CD80}"
DXF_TRANSLATOR_CLSID = "{C24E3AC4-122E-11D5-8E91-0010B541CD80}"
PARASOLID_TEXT_TRANSLATOR_CLSID = "{8F9D3571-3CB8-42F7-8AFF-2DB2779C8465}"
PARASOLID_BINARY_TRANSLATOR_CLSID = "{A8F8F8E5-BBAB-4F74-8B1B-AC011251F8AC}"
JT_TRANSLATOR_CLSID = "{16625A0E-F58C-4488-A969-E7EC4F99CACD}"

# Verified Autodesk Inventor Import Translator & Simulation/Studio Add-in CLSIDs
# (Verified directly against installed Inventor 2021 *.addin manifests)
STL_IMPORT_TRANSLATOR_CLSID = "{81CA7D27-2DBE-4058-8188-9136F85FC859}"
OBJ_IMPORT_TRANSLATOR_CLSID = "{C420F7E4-98FD-4A57-BC1E-04D1D683EFDF}"
DYNAMIC_SIMULATION_ADDIN_CLSID = "{24307C2D-2E7F-486F-94A0-0B45E11CB3F6}"
INVENTOR_STUDIO_ADDIN_CLSID = "{F3D38928-74D1-4814-8C24-A74CE8F3B2E3}"
DESIGN_ACCELERATOR_ADDIN_CLSID = "{BB8FE430-83BF-418D-8DF9-9B323D3DB9B9}"

CORE_TRANSLATOR_CLSIDS: dict[str, str] = {
    "STEP": STEP_TRANSLATOR_CLSID,
    "PDF": PDF_TRANSLATOR_CLSID,
}

IMPORT_TRANSLATOR_CLSIDS: dict[str, str] = {
    "STL": STL_IMPORT_TRANSLATOR_CLSID,
    "OBJ": OBJ_IMPORT_TRANSLATOR_CLSID,
}

SIMULATION_ADDIN_CLSIDS: dict[str, str] = {
    "DYNAMIC_SIMULATION": DYNAMIC_SIMULATION_ADDIN_CLSID,
    "INVENTOR_STUDIO": INVENTOR_STUDIO_ADDIN_CLSID,
    "DESIGN_ACCELERATOR": DESIGN_ACCELERATOR_ADDIN_CLSID,
}

TRANSLATOR_CLSIDS: dict[str, str] = {
    "STEP": STEP_TRANSLATOR_CLSID,
    "STL": STL_TRANSLATOR_CLSID,
    "STL_IMPORT": STL_IMPORT_TRANSLATOR_CLSID,
    "IGES": IGES_TRANSLATOR_CLSID,
    "SAT": SAT_TRANSLATOR_CLSID,
    "OBJ": OBJ_TRANSLATOR_CLSID,
    "OBJ_IMPORT": OBJ_IMPORT_TRANSLATOR_CLSID,
    "PDF": PDF_TRANSLATOR_CLSID,
    "DWG": DWG_TRANSLATOR_CLSID,
    "DXF": DXF_TRANSLATOR_CLSID,
    "PARASOLID_TEXT": PARASOLID_TEXT_TRANSLATOR_CLSID,
    "PARASOLID_BINARY": PARASOLID_BINARY_TRANSLATOR_CLSID,
    "JT": JT_TRANSLATOR_CLSID,
}

VIEW_ORIENTATION_NAMES: dict[int, str] = {
    int(ViewOrientationTypeEnum.kDefaultViewOrientation): "default",
    int(ViewOrientationTypeEnum.kTopViewOrientation): "top",
    int(ViewOrientationTypeEnum.kRightViewOrientation): "right",
    int(ViewOrientationTypeEnum.kBackViewOrientation): "back",
    int(ViewOrientationTypeEnum.kBottomViewOrientation): "bottom",
    int(ViewOrientationTypeEnum.kLeftViewOrientation): "left",
    int(ViewOrientationTypeEnum.kIsoTopRightViewOrientation): "iso_top_right",
    int(ViewOrientationTypeEnum.kIsoTopLeftViewOrientation): "iso_top_left",
    int(ViewOrientationTypeEnum.kIsoBottomRightViewOrientation): "iso_bottom_right",
    int(ViewOrientationTypeEnum.kIsoBottomLeftViewOrientation): "iso_bottom_left",
    int(ViewOrientationTypeEnum.kArbitraryViewOrientation): "arbitrary",
    int(ViewOrientationTypeEnum.kFrontViewOrientation): "front",
    int(ViewOrientationTypeEnum.kCurrentViewOrientation): "current",
    int(ViewOrientationTypeEnum.kSavedCameraViewOrientation): "saved_camera",
}

# Standard Autodesk Inventor iProperty Set Names and OLE/COM FormatIDs (InternalName)
PROPERTY_SET_SUMMARY_NAME = "Inventor Summary Information"
PROPERTY_SET_DOC_SUMMARY_NAME = "Inventor Document Summary Information"
PROPERTY_SET_DESIGN_TRACKING_NAME = "Design Tracking Properties"
PROPERTY_SET_USER_DEFINED_NAME = "Inventor User Defined Properties"

PROPERTY_SET_SUMMARY_FMTID = "{F29F85E0-4FF9-1068-AB91-08002B27B3D9}"
PROPERTY_SET_DOC_SUMMARY_FMTID = "{D5CDD502-2E9C-101B-9397-08002B2CF9AE}"
PROPERTY_SET_DESIGN_TRACKING_FMTID = "{32853F0F-3444-11D1-9E93-0060B03C1CA6}"
PROPERTY_SET_USER_DEFINED_FMTID = "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}"

PROPERTY_SET_FORMAT_IDS: dict[str, str] = {
    PROPERTY_SET_SUMMARY_NAME: PROPERTY_SET_SUMMARY_FMTID,
    PROPERTY_SET_DOC_SUMMARY_NAME: PROPERTY_SET_DOC_SUMMARY_FMTID,
    PROPERTY_SET_DESIGN_TRACKING_NAME: PROPERTY_SET_DESIGN_TRACKING_FMTID,
    PROPERTY_SET_USER_DEFINED_NAME: PROPERTY_SET_USER_DEFINED_FMTID,
}

PROPERTY_SET_NAMES_BY_FMTID: dict[str, str] = {
    fmtid.upper(): name for name, fmtid in PROPERTY_SET_FORMAT_IDS.items()
}

# Top-level Phase 1B-2a enum aliases
kAssetTypeAppearance = int(AssetTypeEnum.kAssetTypeAppearance)
kAssetTypeMaterial = int(AssetTypeEnum.kAssetTypeMaterial)
kAssetTypePhysicalProperties = int(AssetTypeEnum.kAssetTypePhysicalProperties)
kAssetValueTypeColor = int(AssetValueTypeEnum.kAssetValueTypeColor)
kAssetValueTypeFloat = int(AssetValueTypeEnum.kAssetValueTypeFloat)
kModelParameter = int(ParameterTypeEnum.kModelParameter)
kUserParameter = int(ParameterTypeEnum.kUserParameter)
kReferenceParameter = int(ParameterTypeEnum.kReferenceParameter)
k_High = int(MassPropertiesAccuracyEnum.k_High)
k_VeryHigh = int(MassPropertiesAccuracyEnum.k_VeryHigh)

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
    int(DocumentTypeEnum.kNestingDocument): "Nesting",
}

UNITS_TYPE_NAMES: dict[int, str] = {
    int(UnitsTypeEnum.kUnitlessUnits): "ul",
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
    int(UnitsTypeEnum.kTextUnits): "text",
    int(UnitsTypeEnum.kBooleanUnits): "bool",
}

PARAMETER_TYPE_NAMES: dict[int, str] = {
    int(ParameterTypeEnum.kModelParameter): "model",
    int(ParameterTypeEnum.kReferenceParameter): "reference",
    int(ParameterTypeEnum.kTableParameter): "table",
    int(ParameterTypeEnum.kUserParameter): "user",
    int(ParameterTypeEnum.kDerivedParameter): "derived",
}

TOLERANCE_TYPE_NAMES: dict[int, str] = {
    int(ToleranceTypeEnum.kDefaultTolerance): "default",
    int(ToleranceTypeEnum.kOverrideTolerance): "override",
    int(ToleranceTypeEnum.kSymmetricTolerance): "symmetric",
    int(ToleranceTypeEnum.kDeviationTolerance): "deviation",
    int(ToleranceTypeEnum.kLimitsStackedTolerance): "limits_stacked",
    int(ToleranceTypeEnum.kLimitLinearTolerance): "limits_linear",
    int(ToleranceTypeEnum.kMaxTolerance): "max",
    int(ToleranceTypeEnum.kMinTolerance): "min",
    int(ToleranceTypeEnum.kLimitsFitsStackedTolerance): "limits_fits_stacked",
    int(ToleranceTypeEnum.kLimitsFitsLinearTolerance): "limits_fits_linear",
    int(ToleranceTypeEnum.kLimitsFitsShowSizeTolerance): "limits_fits_show_size",
    int(ToleranceTypeEnum.kLimitsFitsShowTolerance): "limits_fits_show_tolerance",
    int(ToleranceTypeEnum.kBasicTolerance): "basic",
    int(ToleranceTypeEnum.kReferenceTolerance): "reference",
}

MASS_ACCURACY_NAMES: dict[int, str] = {
    int(MassPropertiesAccuracyEnum.k_Low): "low",
    int(MassPropertiesAccuracyEnum.k_Medium): "medium",
    int(MassPropertiesAccuracyEnum.k_High): "high",
    int(MassPropertiesAccuracyEnum.k_VeryHigh): "very_high",
    int(MassPropertiesAccuracyEnum.k_None): "none",
}

ASSET_TYPE_NAMES: dict[int, str] = {
    int(AssetTypeEnum.kAssetTypeAppearance): "appearance",
    int(AssetTypeEnum.kAssetTypeMaterial): "material",
    int(AssetTypeEnum.kAssetTypePhysicalProperties): "physical_properties",
    int(AssetTypeEnum.kAssetTypeUnknown): "unknown",
}

APPEARANCE_SOURCE_NAMES: dict[int, str] = {
    int(AppearanceSourceTypeEnum.kOverrideAppearance): "override",
    int(AppearanceSourceTypeEnum.kFeatureAppearance): "feature",
    int(AppearanceSourceTypeEnum.kBodyAppearance): "body",
    int(AppearanceSourceTypeEnum.kPartAppearance): "part",
    int(AppearanceSourceTypeEnum.kWeldsAppearance): "welds",
    int(AppearanceSourceTypeEnum.kMaterialAppearance): "material",
    int(AppearanceSourceTypeEnum.kComponentOccurrenceAppearance): "occurrence",
    int(AppearanceSourceTypeEnum.kDefaultAppearance): "default",
    int(AppearanceSourceTypeEnum.kMeshFeatureAppearance): "mesh_feature",
}

CURVE_TYPE_NAMES: dict[int, str] = {
    int(CurveTypeEnum.kUnknownCurve): "unknown",
    int(CurveTypeEnum.kLineCurve): "line",
    int(CurveTypeEnum.kLineSegmentCurve): "line",
    int(CurveTypeEnum.kCircleCurve): "circle",
    int(CurveTypeEnum.kCircularArcCurve): "arc",
    int(CurveTypeEnum.kEllipseFullCurve): "ellipse",
    int(CurveTypeEnum.kEllipticalArcCurve): "elliptical_arc",
    int(CurveTypeEnum.kBSplineCurve): "bspline",
    int(CurveTypeEnum.kPolylineCurve): "polyline",
}

SURFACE_TYPE_NAMES: dict[int, str] = {
    int(SurfaceTypeEnum.kUnknownSurface): "unknown",
    int(SurfaceTypeEnum.kPlaneSurface): "plane",
    int(SurfaceTypeEnum.kCylinderSurface): "cylinder",
    int(SurfaceTypeEnum.kEllipticalCylinderSurface): "elliptical_cylinder",
    int(SurfaceTypeEnum.kConeSurface): "cone",
    int(SurfaceTypeEnum.kEllipticalConeSurface): "elliptical_cone",
    int(SurfaceTypeEnum.kTorusSurface): "torus",
    int(SurfaceTypeEnum.kSphereSurface): "sphere",
    int(SurfaceTypeEnum.kBSplineSurface): "bspline",
}

CONSTRAINT_STATUS_NAMES: dict[int, str] = {
    int(ConstraintStatusEnum.kFullyConstrainedConstraintStatus): "fully_constrained",
    int(ConstraintStatusEnum.kUnderConstrainedConstraintStatus): "under_constrained",
    int(ConstraintStatusEnum.kOverConstrainedConstraintStatus): "over_constrained",
    int(ConstraintStatusEnum.kUnknownConstraintStatus): "unknown",
}

HEALTH_STATUS_NAMES: dict[int, str] = {
    int(HealthStatusEnum.kUnknownHealth): "unknown",
    int(HealthStatusEnum.kUpToDateHealth): "up_to_date",
    int(HealthStatusEnum.kOutOfDateHealth): "out_of_date",
    int(HealthStatusEnum.kDriverLostHealth): "driver_lost",
    int(HealthStatusEnum.kInErrorHealth): "in_error",
    int(HealthStatusEnum.kDeletedHealth): "deleted",
    int(HealthStatusEnum.kCannotComputeHealth): "cannot_compute",
    int(HealthStatusEnum.kSuppressedHealth): "suppressed",
    int(HealthStatusEnum.kBeyondStopNodeHealth): "beyond_stop_node",
    int(HealthStatusEnum.kInconsistentHealth): "inconsistent",
    int(HealthStatusEnum.kRedundantHealth): "redundant",
    int(HealthStatusEnum.kNewlyAddedHealth): "newly_added",
    int(HealthStatusEnum.kInvalidLimitsHealth): "invalid_limits",
    int(HealthStatusEnum.kJointDOFLockedHealth): "joint_dof_locked",
}

GEOMETRIC_CONSTRAINT_OBJECT_NAMES: dict[int, str] = {
    int(ObjectTypeEnum.kCoincidentConstraintObject): "coincident",
    int(ObjectTypeEnum.kCollinearConstraintObject): "collinear",
    int(ObjectTypeEnum.kConcentricConstraintObject): "concentric",
    int(ObjectTypeEnum.kSplineFitPointConstraintObject): "spline_fit_point",
    int(ObjectTypeEnum.kOffsetConstraintObject): "offset",
    int(ObjectTypeEnum.kEqualLengthConstraintObject): "equal_length",
    int(ObjectTypeEnum.kEqualRadiusConstraintObject): "equal_radius",
    int(ObjectTypeEnum.kGroundConstraintObject): "ground",
    int(ObjectTypeEnum.kHorizontalConstraintObject): "horizontal",
    int(ObjectTypeEnum.kHorizontalAlignConstraintObject): "horizontal_align",
    int(ObjectTypeEnum.kMidpointConstraintObject): "midpoint",
    int(ObjectTypeEnum.kParallelConstraintObject): "parallel",
    int(ObjectTypeEnum.kPerpendicularConstraintObject): "perpendicular",
    int(ObjectTypeEnum.kSymmetryConstraintObject): "symmetry",
    int(ObjectTypeEnum.kTangentSketchConstraintObject): "tangent",
    int(ObjectTypeEnum.kVerticalConstraintObject): "vertical",
    int(ObjectTypeEnum.kVerticalAlignConstraintObject): "vertical_align",
    int(ObjectTypeEnum.kPatternConstraintObject): "pattern",
    int(ObjectTypeEnum.kSmoothConstraintObject): "smooth",
}

DIMENSION_CONSTRAINT_OBJECT_NAMES: dict[int, str] = {
    int(ObjectTypeEnum.kOffsetDimConstraintObject): "offset",
    int(ObjectTypeEnum.kTwoPointDistanceDimConstraintObject): "distance",
    int(ObjectTypeEnum.kTwoLineAngleDimConstraintObject): "angle",
    int(ObjectTypeEnum.kThreePointAngleDimConstraintObject): "three_point_angle",
    int(ObjectTypeEnum.kDiameterDimConstraintObject): "diameter",
    int(ObjectTypeEnum.kRadiusDimConstraintObject): "radius",
    int(ObjectTypeEnum.kTangentDistanceDimConstraintObject): "tangent_distance",
    int(ObjectTypeEnum.kEllipseRadiusDimConstraintObject): "ellipse_radius",
    int(ObjectTypeEnum.kArcLengthDimConstraintObject): "arc_length",
}

ANGULAR_DIMENSION_OBJECT_TYPES: frozenset[int] = frozenset(
    {
        int(ObjectTypeEnum.kTwoLineAngleDimConstraintObject),
        int(ObjectTypeEnum.kThreePointAngleDimConstraintObject),
    }
)

HOLE_TYPE_NAMES: dict[int, str] = {
    int(HoleTypeEnum.kDrilledHole): "drilled",
    int(HoleTypeEnum.kCounterSinkHole): "countersink",
    int(HoleTypeEnum.kCounterBoreHole): "counterbore",
    int(HoleTypeEnum.kSpotFaceHole): "spotface",
}

SHELL_DIRECTION_NAMES: dict[int, str] = {
    int(ShellDirectionEnum.kInsideShellDirection): "inside",
    int(ShellDirectionEnum.kOutsideShellDirection): "outside",
    int(ShellDirectionEnum.kBothSidesShellDirection): "both",
}

FEATURE_OBJECT_TYPE_NAMES: dict[int, str] = {
    int(ObjectTypeEnum.kExtrudeFeatureObject): "extrude",
    int(ObjectTypeEnum.kRevolveFeatureObject): "revolve",
    int(ObjectTypeEnum.kHoleFeatureObject): "hole",
    int(ObjectTypeEnum.kFilletFeatureObject): "fillet",
    int(ObjectTypeEnum.kChamferFeatureObject): "chamfer",
    int(ObjectTypeEnum.kShellFeatureObject): "shell",
    int(ObjectTypeEnum.kRectangularPatternFeatureObject): "rectangular_pattern",
    int(ObjectTypeEnum.kCircularPatternFeatureObject): "circular_pattern",
    int(ObjectTypeEnum.kMirrorFeatureObject): "mirror",
    int(ObjectTypeEnum.kRibFeatureObject): "rib",
    int(ObjectTypeEnum.kCoilFeatureObject): "coil",
    int(ObjectTypeEnum.kMeshFeatureObject): "mesh_feature",
    # Sheet Metal features (Phase 3A)
    int(ObjectTypeEnum.kFaceFeatureObject): "sheet_metal_face",
    int(ObjectTypeEnum.kFlangeFeatureObject): "flange",
    int(ObjectTypeEnum.kContourFlangeFeatureObject): "contour_flange",
    int(ObjectTypeEnum.kCutFeatureObject): "sheet_metal_cut",
    int(ObjectTypeEnum.kHemFeatureObject): "hem",
    int(ObjectTypeEnum.kFoldFeatureObject): "fold",
    int(ObjectTypeEnum.kBendFeatureObject): "bend",
    int(ObjectTypeEnum.kCornerFeatureObject): "corner_seam",
    int(ObjectTypeEnum.kCornerRoundFeatureObject): "corner_round",
    int(ObjectTypeEnum.kCornerChamferFeatureObject): "corner_chamfer",
    int(ObjectTypeEnum.kPunchToolFeatureObject): "punch_tool",
    int(ObjectTypeEnum.kUnfoldFeatureObject): "unfold",
    int(ObjectTypeEnum.kRefoldFeatureObject): "refold",
    int(ObjectTypeEnum.kRipFeatureObject): "rip",
    int(ObjectTypeEnum.kLoftedFlangeFeatureObject): "lofted_flange",
}


def hole_type_name(hole_type: int) -> str:
    """Return a normalized lowercase label for a HoleTypeEnum integer."""
    return HOLE_TYPE_NAMES.get(int(hole_type), f"unknown({hole_type})")


def shell_direction_name(direction: int) -> str:
    """Return a normalized lowercase label for a ShellDirectionEnum integer."""
    return SHELL_DIRECTION_NAMES.get(int(direction), f"unknown({direction})")


def feature_object_type_name(obj_type: int) -> str:
    """Return a normalized lowercase feature kind label for an ObjectTypeEnum integer."""
    return FEATURE_OBJECT_TYPE_NAMES.get(int(obj_type), f"feature({obj_type})")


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


def curve_type_name(curve_type: int) -> str:
    """Return a normalized lowercase curve label for a CurveTypeEnum integer."""
    return CURVE_TYPE_NAMES.get(int(curve_type), f"unknown({curve_type})")


def surface_type_name(surface_type: int) -> str:
    """Return a normalized lowercase surface label for a SurfaceTypeEnum integer."""
    return SURFACE_TYPE_NAMES.get(int(surface_type), f"unknown({surface_type})")


def constraint_status_name(status: int) -> str:
    """Return a normalized lowercase status label for a ConstraintStatusEnum integer."""
    return CONSTRAINT_STATUS_NAMES.get(int(status), f"unknown({status})")


def health_status_name(status: int) -> str:
    """Return a normalized lowercase health label for a HealthStatusEnum integer."""
    return HEALTH_STATUS_NAMES.get(int(status), f"unknown({status})")


def parameter_type_name(param_type: int) -> str:
    """Return a normalized lowercase label for a ParameterTypeEnum integer."""
    return PARAMETER_TYPE_NAMES.get(int(param_type), f"unknown({param_type})")


def tolerance_type_name(tol_type: int) -> str:
    """Return a normalized lowercase label for a ToleranceTypeEnum integer."""
    return TOLERANCE_TYPE_NAMES.get(int(tol_type), f"unknown({tol_type})")


def mass_accuracy_name(accuracy: int) -> str:
    """Return a normalized lowercase label for a MassPropertiesAccuracyEnum integer."""
    return MASS_ACCURACY_NAMES.get(int(accuracy), f"unknown({accuracy})")


def asset_type_name(asset_type: int) -> str:
    """Return a normalized lowercase label for an AssetTypeEnum integer."""
    return ASSET_TYPE_NAMES.get(int(asset_type), f"unknown({asset_type})")


def appearance_source_name(source_type: int) -> str:
    """Return a normalized lowercase label for an AppearanceSourceTypeEnum integer."""
    return APPEARANCE_SOURCE_NAMES.get(int(source_type), f"unknown({source_type})")


def view_orientation_name(orientation: int) -> str:
    """Return a normalized lowercase label for a ViewOrientationTypeEnum integer."""
    return VIEW_ORIENTATION_NAMES.get(int(orientation), f"unknown({orientation})")


SHEET_SIZE_NAMES: dict[int, str] = {
    int(DrawingSheetSizeEnum.kDefaultDrawingSheetSize): "default",
    int(DrawingSheetSizeEnum.kCustomDrawingSheetSize): "custom",
    int(DrawingSheetSizeEnum.kA0DrawingSheetSize): "A0",
    int(DrawingSheetSizeEnum.kA1DrawingSheetSize): "A1",
    int(DrawingSheetSizeEnum.kA2DrawingSheetSize): "A2",
    int(DrawingSheetSizeEnum.kA3DrawingSheetSize): "A3",
    int(DrawingSheetSizeEnum.kA4DrawingSheetSize): "A4",
}

PAGE_ORIENTATION_NAMES: dict[int, str] = {
    int(PageOrientationTypeEnum.kDefaultPageOrientation): "default",
    int(PageOrientationTypeEnum.kLandscapePageOrientation): "landscape",
    int(PageOrientationTypeEnum.kPortraitPageOrientation): "portrait",
}

DRAWING_VIEW_TYPE_NAMES: dict[int, str] = {
    int(DrawingViewTypeEnum.kDefaultDrawingViewType): "default",
    int(DrawingViewTypeEnum.kCustomDrawingViewType): "custom",
    int(DrawingViewTypeEnum.kAuxiliaryDrawingViewType): "auxiliary",
    int(DrawingViewTypeEnum.kOLEAttachmentDrawingViewType): "ole_attachment",
    int(DrawingViewTypeEnum.kStandardDrawingViewType): "standard",
    int(DrawingViewTypeEnum.kDetailDrawingViewType): "detail",
    int(DrawingViewTypeEnum.kSectionDrawingViewType): "section",
    int(DrawingViewTypeEnum.kProjectedDrawingViewType): "projected",
    int(DrawingViewTypeEnum.kDraftDrawingViewType): "draft",
    int(DrawingViewTypeEnum.kAssociativeDraftDrawingViewType): "associative_draft",
    int(DrawingViewTypeEnum.kOverlayDrawingViewType): "overlay",
}

DRAWING_VIEW_STYLE_NAMES: dict[int, str] = {
    int(DrawingViewStyleEnum.kHiddenLineDrawingViewStyle): "hidden_line",
    int(DrawingViewStyleEnum.kHiddenLineRemovedDrawingViewStyle): "hidden_line_removed",
    int(DrawingViewStyleEnum.kShadedDrawingViewStyle): "shaded",
    int(DrawingViewStyleEnum.kFromBaseDrawingViewStyle): "from_base",
    int(DrawingViewStyleEnum.kShadedHiddenLineDrawingViewStyle): "shaded_hidden_line",
}


def sheet_size_name(sheet_size: int) -> str:
    """Return a paper size label for a DrawingSheetSizeEnum integer."""
    return SHEET_SIZE_NAMES.get(int(sheet_size), f"unknown({sheet_size})")


def page_orientation_name(orientation: int) -> str:
    """Return a lowercase label for a PageOrientationTypeEnum integer."""
    return PAGE_ORIENTATION_NAMES.get(int(orientation), f"unknown({orientation})")


def drawing_view_type_name(view_type: int) -> str:
    """Return a normalized lowercase label for a DrawingViewTypeEnum integer."""
    return DRAWING_VIEW_TYPE_NAMES.get(int(view_type), f"unknown({view_type})")


def drawing_view_style_name(view_style: int) -> str:
    """Return a normalized lowercase label for a DrawingViewStyleEnum integer."""
    return DRAWING_VIEW_STYLE_NAMES.get(int(view_style), f"unknown({view_style})")


GEOMETRIC_CHARACTERISTIC_NAMES: dict[int, str] = {
    int(GeometricCharacteristicEnum.kStraightness): "straightness",
    int(GeometricCharacteristicEnum.kFlatness): "flatness",
    int(GeometricCharacteristicEnum.kCircularity): "circularity",
    int(GeometricCharacteristicEnum.kCylindricity): "cylindricity",
    int(GeometricCharacteristicEnum.kProfileOfAnyLine): "line_profile",
    int(GeometricCharacteristicEnum.kProfileOfAnySurface): "surface_profile",
    int(GeometricCharacteristicEnum.kAngularity): "angularity",
    int(GeometricCharacteristicEnum.kPerpendicularity): "perpendicularity",
    int(GeometricCharacteristicEnum.kParallelism): "parallelism",
    int(GeometricCharacteristicEnum.kPosition): "position",
    int(GeometricCharacteristicEnum.kConcentricityAndCoaxiality): "concentricity",
    int(GeometricCharacteristicEnum.kSymmetry): "symmetry",
    int(GeometricCharacteristicEnum.kCircularRunout): "circular_runout",
    int(GeometricCharacteristicEnum.kTotalRunout): "total_runout",
    int(GeometricCharacteristicEnum.kCircularRunoutFilled): "circular_runout_filled",
    int(GeometricCharacteristicEnum.kTotalRunoutFilled): "total_runout_filled",
    int(GeometricCharacteristicEnum.kAxisIntersection): "axis_intersection",
    int(GeometricCharacteristicEnum.kParallelProfile): "parallel_profile",
    int(GeometricCharacteristicEnum.kProfileOfASection): "section_profile",
    int(GeometricCharacteristicEnum.kAxiality): "axiality",
}

SURFACE_TEXTURE_TYPE_NAMES: dict[int, str] = {
    int(SurfaceTextureTypeEnum.kBasicSurfaceType): "basic",
    int(SurfaceTextureTypeEnum.kMaterialRemovalRequiredSurfaceType): "material_removal_required",
    int(SurfaceTextureTypeEnum.kMaterialRemovalProhibitedSurfaceType): "material_removal_prohibited",
}

LAY_DIRECTION_NAMES: dict[int, str] = {
    int(LayDirectionTypeEnum.kParallelToPlaneOfProjection): "parallel",
    int(LayDirectionTypeEnum.kPerpendicularToPlaneOfProjection): "perpendicular",
    int(LayDirectionTypeEnum.kAngularInBothDirections): "crossed",
    int(LayDirectionTypeEnum.kMultidirectional): "multidirectional",
    int(LayDirectionTypeEnum.kCircularRelativeToCenter): "circular",
    int(LayDirectionTypeEnum.kRadialRelativeToCenter): "radial",
    int(LayDirectionTypeEnum.kParticulateNondirectional): "particulate",
}

PARTS_LIST_LEVEL_NAMES: dict[int, str] = {
    int(PartsListLevelEnum.kStructured): "structured",
    int(PartsListLevelEnum.kPartsOnly): "parts_only",
    int(PartsListLevelEnum.kStructuredAllLevels): "structured_all_levels",
}

TABLE_DIRECTION_NAMES: dict[int, str] = {
    int(TableDirectionEnum.kTopDownDirection): "top_down",
    int(TableDirectionEnum.kBottomUpDirection): "bottom_up",
}

HEADING_PLACEMENT_NAMES: dict[int, str] = {
    int(HeadingPlacementEnum.kHeadingAtTop): "top",
    int(HeadingPlacementEnum.kHeadingAtBottom): "bottom",
    int(HeadingPlacementEnum.kNoHeading): "none",
}

BALLOON_TYPE_NAMES: dict[int, str] = {
    int(BalloonTypeEnum.kCircularWithOneEntryBalloonType): "circular_one",
    int(BalloonTypeEnum.kCircularWithTwoEntriesBalloonType): "circular_two",
    int(BalloonTypeEnum.kHexagonBalloonType): "hexagon",
    int(BalloonTypeEnum.kLinearBalloonType): "linear",
    int(BalloonTypeEnum.kNoneBalloonType): "none",
    int(BalloonTypeEnum.kSketchedSymbolBalloonType): "sketched_symbol",
    int(BalloonTypeEnum.kRectangleBalloonType): "rectangle",
}


def geometric_characteristic_name(code: int) -> str:
    """Return a normalized lowercase label for a GeometricCharacteristicEnum integer."""
    return GEOMETRIC_CHARACTERISTIC_NAMES.get(int(code), f"unknown({code})")


def surface_texture_type_name(code: int) -> str:
    """Return a normalized lowercase label for a SurfaceTextureTypeEnum integer."""
    return SURFACE_TEXTURE_TYPE_NAMES.get(int(code), f"unknown({code})")


def lay_direction_name(code: int) -> str:
    """Return a normalized lowercase label for a LayDirectionTypeEnum integer."""
    return LAY_DIRECTION_NAMES.get(int(code), f"unknown({code})")


def parts_list_level_name(code: int) -> str:
    """Return a normalized lowercase label for a PartsListLevelEnum integer."""
    return PARTS_LIST_LEVEL_NAMES.get(int(code), f"unknown({code})")


def table_direction_name(code: int) -> str:
    """Return a normalized lowercase label for a TableDirectionEnum integer."""
    return TABLE_DIRECTION_NAMES.get(int(code), f"unknown({code})")


def heading_placement_name(code: int) -> str:
    """Return a normalized lowercase label for a HeadingPlacementEnum integer."""
    return HEADING_PLACEMENT_NAMES.get(int(code), f"unknown({code})")


def balloon_type_name(code: int) -> str:
    """Return a normalized lowercase label for a BalloonTypeEnum integer."""
    return BALLOON_TYPE_NAMES.get(int(code), f"unknown({code})")


# Document SubType GUIDs (Autodesk Inventor DocumentSubTypeID constants)
MODELING_PART_SUBTYPE_GUID = "{4D29B490-49B2-11D0-93C3-7E0706000000}"
SHEET_METAL_SUBTYPE_GUID = "{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}"
ASSEMBLY_SUBTYPE_GUID = "{E60F81E1-49B3-11D0-93C3-7E0706000000}"
WELDMENT_ASSEMBLY_SUBTYPE_GUID = "{28EC8354-9024-440F-A8A2-0E0E55D635B0}"

# Pack & Go COM Library & Apprentice Server GUIDs (Inventor 2021 DTPackAndGo.tlb / DTInterop.dll verified)
PACK_AND_GO_TYPELIB_GUID = "{323DC6C3-1D31-4AD0-8FF3-5926D63DF6C7}"
PACK_AND_GO_COMPONENT_CLSID = "{F2D4F4E5-EEA1-46FF-A83B-A270C92DAE4B}"
PACK_AND_GO_CLSID = "{FD703B01-4362-423E-9BDB-91BDCB16C1C9}"
APPRENTICE_SERVER_PROGID = "Inventor.ApprenticeServer"
APPRENTICE_SERVER_CLSID = "{C343ED84-A129-11D3-B799-0060B0F159EF}"

BOM_STRUCTURE_NAMES: dict[int, str] = {
    int(BOMStructureEnum.kDefaultBOMStructure): "default",
    int(BOMStructureEnum.kNormalBOMStructure): "normal",
    int(BOMStructureEnum.kPhantomBOMStructure): "phantom",
    int(BOMStructureEnum.kReferenceBOMStructure): "reference",
    int(BOMStructureEnum.kPurchasedBOMStructure): "purchased",
    int(BOMStructureEnum.kInseparableBOMStructure): "inseparable",
    int(BOMStructureEnum.kVariesBOMStructure): "varies",
}

BOM_VIEW_TYPE_NAMES: dict[int, str] = {
    int(BOMViewTypeEnum.kModelDataBOMViewType): "model_data",
    int(BOMViewTypeEnum.kStructuredBOMViewType): "structured",
    int(BOMViewTypeEnum.kPartsOnlyBOMViewType): "parts_only",
}

ASSEMBLY_CONSTRAINT_TYPE_NAMES: dict[int, str] = {
    int(ObjectTypeEnum.kMateConstraintObject): "mate",
    int(ObjectTypeEnum.kFlushConstraintObject): "flush",
    int(ObjectTypeEnum.kInsertConstraintObject): "insert",
    int(ObjectTypeEnum.kAngleConstraintObject): "angle",
    int(ObjectTypeEnum.kTangentConstraintObject): "tangent",
    int(ObjectTypeEnum.kTransitionalConstraintObject): "transitional",
    int(ObjectTypeEnum.kRotateRotateConstraintObject): "rotate_rotate",
    int(ObjectTypeEnum.kRotateTranslateConstraintObject): "rotate_translate",
    int(ObjectTypeEnum.kTranslateTranslateConstraintObject): "translate_translate",
    int(ObjectTypeEnum.kAssemblySymmetryConstraintObject): "symmetry",
}

BEND_POSITION_NAMES: dict[int, str] = {
    int(BendPositionEnum.kBendPositionOutsideBaseFace): "outside_base_face",
    int(BendPositionEnum.kBendPositionAdjacentFace): "adjacent_face",
    int(BendPositionEnum.kBendPositionInsideBendFace): "inside_bend_face",
    int(BendPositionEnum.kBendPositionTangentToSideFace): "tangent_to_side_face",
    int(BendPositionEnum.kBendPositionInnerEdgeOffset): "inner_edge_offset",
    int(BendPositionEnum.kBendPositionOuterEdgeOffset): "outer_edge_offset",
    int(BendPositionEnum.kBendPositionInsideReferencePlane): "inside_reference_plane",
    int(BendPositionEnum.kBendPositionOutsideReferencePlane): "outside_reference_plane",
}

BEND_RELIEF_SHAPE_NAMES: dict[int, str] = {
    int(BendReliefShapeEnum.kStraightBendReliefShape): "straight",
    int(BendReliefShapeEnum.kRoundBendReliefShape): "round",
    int(BendReliefShapeEnum.kDefaultBendReliefShape): "default",
    int(BendReliefShapeEnum.kTearBendReliefShape): "tear",
}

CORNER_RELIEF_SHAPE_NAMES: dict[int, str] = {
    int(CornerReliefShapeEnum.kRoundCornerReliefShape): "round",
    int(CornerReliefShapeEnum.kSquareCornerReliefShape): "square",
    int(CornerReliefShapeEnum.kTearCornerReliefShape): "tear",
    int(CornerReliefShapeEnum.kTrimToBendReliefShape): "trim_to_bend",
    int(CornerReliefShapeEnum.kLinearWeldReliefShape): "linear_weld",
    int(CornerReliefShapeEnum.kDefaultCornerReliefShape): "default",
    int(CornerReliefShapeEnum.kArcWeldCornerReliefShape): "arc_weld",
    int(CornerReliefShapeEnum.kNoReplacementCornerReliefShape): "no_replacement",
    int(CornerReliefShapeEnum.kIntersectionCornerReliefShape): "intersection",
    int(CornerReliefShapeEnum.kFullRoundCornerReliefShape): "full_round",
    int(CornerReliefShapeEnum.kRoundWithRadiusCornerReliefShape): "round_with_radius",
    int(CornerReliefShapeEnum.kLaserWeldReliefShape): "laser_weld",
}

HEM_TYPE_NAMES: dict[int, str] = {
    int(HemTypeEnum.kSingleHemType): "single",
    int(HemTypeEnum.kTeardropHemType): "teardrop",
    int(HemTypeEnum.kRolledHemType): "rolled",
    int(HemTypeEnum.kDoubleHemType): "double",
}


def bom_structure_name(code: int) -> str:
    """Return a normalized lowercase label for a BOMStructureEnum integer."""
    return BOM_STRUCTURE_NAMES.get(int(code), f"unknown({code})")


def bom_view_type_name(code: int) -> str:
    """Return a normalized lowercase label for a BOMViewTypeEnum integer."""
    return BOM_VIEW_TYPE_NAMES.get(int(code), f"unknown({code})")


def constraint_object_type_name(code: int) -> str:
    """Return a normalized lowercase label for an AssemblyConstraint ObjectTypeEnum integer."""
    return ASSEMBLY_CONSTRAINT_TYPE_NAMES.get(int(code), f"constraint({code})")


def bend_position_name(code: int) -> str:
    """Return a normalized lowercase label for a BendPositionEnum integer."""
    return BEND_POSITION_NAMES.get(int(code), f"unknown({code})")


def bend_relief_shape_name(code: int) -> str:
    """Return a normalized lowercase label for a BendReliefShapeEnum integer."""
    return BEND_RELIEF_SHAPE_NAMES.get(int(code), f"unknown({code})")


def corner_relief_shape_name(code: int) -> str:
    """Return a normalized lowercase label for a CornerReliefShapeEnum integer."""
    return CORNER_RELIEF_SHAPE_NAMES.get(int(code), f"unknown({code})")


def hem_type_name(code: int) -> str:
    """Return a normalized lowercase label for a HemTypeEnum integer."""
    return HEM_TYPE_NAMES.get(int(code), f"unknown({code})")


REFERENCE_STATUS_NAMES: dict[int, str] = {
    int(ReferenceStatusEnum.kUnknownReference): "unknown",
    int(ReferenceStatusEnum.kUpToDateReference): "up_to_date",
    int(ReferenceStatusEnum.kOutOfDateReference): "out_of_date",
    int(ReferenceStatusEnum.kMissingReference): "missing",
    int(ReferenceStatusEnum.kReplacedReference): "replaced",
}

FILE_TYPE_NAMES: dict[int, str] = {
    int(FileTypeEnum.kUnknownFileType): "unknown",
    int(FileTypeEnum.kPartFileType): "part",
    int(FileTypeEnum.kAssemblyFileType): "assembly",
    int(FileTypeEnum.kDrawingFileType): "drawing",
    int(FileTypeEnum.kPresentationFileType): "presentation",
    int(FileTypeEnum.kDesignElementFileType): "design_element",
    int(FileTypeEnum.kForeignFileType): "foreign",
    int(FileTypeEnum.kAssociativeCADFileType): "associative_cad",
}

WELDMENT_STATE_NAMES: dict[int, str] = {
    int(WeldmentStateEnum.kAssemblyWeldmentState): "assembly",
    int(WeldmentStateEnum.kPreparationsWeldmentState): "preparations",
    int(WeldmentStateEnum.kWeldsWeldmentState): "welds",
    int(WeldmentStateEnum.kMachiningWeldmentState): "machining",
}

WELDMENT_FEATURE_GROUP_NAMES: dict[int, str] = {
    int(WeldmentFeatureGroupEnum.kAssemblyFeatureGroup): "assembly",
    int(WeldmentFeatureGroupEnum.kPreparationsFeatureGroup): "preparations",
    int(WeldmentFeatureGroupEnum.kWeldsFeatureGroup): "welds",
    int(WeldmentFeatureGroupEnum.kMachiningFeatureGroup): "machining",
}

DRAFTING_STANDARD_NAMES: dict[int, str] = {
    int(DraftingStandardEnum.kDefault_DraftingStandard): "default",
    int(DraftingStandardEnum.kOther_DraftingStandard): "other",
    int(DraftingStandardEnum.kANSI_DraftingStandard): "ANSI",
    int(DraftingStandardEnum.kBSI_DraftingStandard): "BSI",
    int(DraftingStandardEnum.kDIN_DraftingStandard): "DIN",
    int(DraftingStandardEnum.kGB_DraftingStandard): "GB",
    int(DraftingStandardEnum.kISO_DraftingStandard): "ISO",
    int(DraftingStandardEnum.kJIS_DraftingStandard): "JIS",
    int(DraftingStandardEnum.kGOST_DraftingStandard): "GOST",
    int(DraftingStandardEnum.kLegacyBSI_DraftingStandard): "legacy_BSI",
    int(DraftingStandardEnum.kLegacyDIN_DraftingStandard): "legacy_DIN",
    int(DraftingStandardEnum.kLegacyGB_DraftingStandard): "legacy_GB",
    int(DraftingStandardEnum.kLegacyISO_DraftingStandard): "legacy_ISO",
    int(DraftingStandardEnum.kLegacyJIS_DraftingStandard): "legacy_JIS",
}

DECIMAL_MARKER_NAMES: dict[int, str] = {
    int(DecimalMarkerTypeEnum.kPeriodDecimalMarker): "period",
    int(DecimalMarkerTypeEnum.kCommaDecimalMarker): "comma",
}

ARROWHEAD_TYPE_NAMES: dict[int, str] = {
    int(ArrowheadTypeEnum.kAsStyleArrowheadType): "as_style",
    int(ArrowheadTypeEnum.kOpenArrowheadType): "open",
    int(ArrowheadTypeEnum.kBlankArrowheadType): "blank",
    int(ArrowheadTypeEnum.kClosedArrowheadType): "closed",
    int(ArrowheadTypeEnum.kFilledArrowheadType): "filled",
    int(ArrowheadTypeEnum.kHalf1FilledArrowheadType): "half1_filled",
    int(ArrowheadTypeEnum.kHalf2FilledArrowheadType): "half2_filled",
    int(ArrowheadTypeEnum.kFlaredArrowheadType): "flared",
    int(ArrowheadTypeEnum.kCircleArrowheadType): "circle",
    int(ArrowheadTypeEnum.kNoneArrowheadType): "none",
    int(ArrowheadTypeEnum.kSmallDotArrowheadType): "small_dot",
    int(ArrowheadTypeEnum.kLargeDotArrowheadType): "large_dot",
    int(ArrowheadTypeEnum.kObliqueArrowheadType): "oblique",
    int(ArrowheadTypeEnum.kOriginArrowheadType): "origin",
    int(ArrowheadTypeEnum.kThickLineArrowheadType): "thick_line",
    int(ArrowheadTypeEnum.kDatum60BlankArrowheadType): "datum_blank",
    int(ArrowheadTypeEnum.kDatum60FilledArrowheadType): "datum_filled",
    int(ArrowheadTypeEnum.kDatum45BlankArrowheadType): "datum45_blank",
    int(ArrowheadTypeEnum.kDatum45FilledArrowheadType): "datum45_filled",
}


def reference_status_name(code: int) -> str:
    """Return a normalized lowercase label for a ReferenceStatusEnum integer."""
    return REFERENCE_STATUS_NAMES.get(int(code), f"unknown({code})")


def file_type_name(code: int) -> str:
    """Return a normalized lowercase label for a FileTypeEnum integer."""
    return FILE_TYPE_NAMES.get(int(code), f"unknown({code})")


def weldment_state_name(code: int) -> str:
    """Return a normalized lowercase label for a WeldmentStateEnum integer."""
    return WELDMENT_STATE_NAMES.get(int(code), f"unknown({code})")


def weldment_feature_group_name(code: int) -> str:
    """Return a normalized lowercase label for a WeldmentFeatureGroupEnum integer."""
    return WELDMENT_FEATURE_GROUP_NAMES.get(int(code), f"unknown({code})")


def drafting_standard_name(code: int) -> str:
    """Return a display label for a DraftingStandardEnum integer."""
    return DRAFTING_STANDARD_NAMES.get(int(code), f"unknown({code})")


def decimal_marker_name(code: int) -> str:
    """Return 'period' or 'comma' for a DecimalMarkerTypeEnum integer."""
    return DECIMAL_MARKER_NAMES.get(int(code), f"unknown({code})")


def arrowhead_type_name(code: int) -> str:
    """Return a normalized lowercase label for an ArrowheadTypeEnum integer."""
    return ARROWHEAD_TYPE_NAMES.get(int(code), f"unknown({code})")


IMPORT_UNITS_TYPE_NAMES: dict[int, str] = {
    int(ImportUnitsTypeEnum.kSourceUnitsType): "source",
    int(ImportUnitsTypeEnum.kInchUnitsType): "in",
    int(ImportUnitsTypeEnum.kFootUnitsType): "ft",
    int(ImportUnitsTypeEnum.kCentimeterUnitsType): "cm",
    int(ImportUnitsTypeEnum.kMillimeterUnitsType): "mm",
    int(ImportUnitsTypeEnum.kMeterUnitsType): "m",
    int(ImportUnitsTypeEnum.kMicronUnitsType): "um",
}

DRIVE_TYPE_NAMES: dict[int, str] = {
    int(DriveTypeEnum.kDriveAngleType): "angle",
    int(DriveTypeEnum.kDriveLinearPositionType): "linear_position",
    int(DriveTypeEnum.kDriveOffsetType): "offset",
    int(DriveTypeEnum.kDriveAngularPositionType): "angular_position",
}


def import_units_type_name(code: int) -> str:
    """Return a normalized unit symbol for an ImportUnitsTypeEnum integer."""
    return IMPORT_UNITS_TYPE_NAMES.get(int(code), f"unknown({code})")


def drive_type_name(code: int) -> str:
    """Return a normalized lowercase label for a DriveTypeEnum integer."""
    return DRIVE_TYPE_NAMES.get(int(code), f"unknown({code})")
