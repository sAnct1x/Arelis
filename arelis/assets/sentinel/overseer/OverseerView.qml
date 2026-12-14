import QtQuick
import QtQuick3D
import QtQuick3D.Helpers
import Arelis.Overseer
import "overseer_camera.js" as Cam
import "overseer_mesh.js" as Mesh
import "overseer_instances.js" as Inst
import "overseer_tentacles.js" as Tent
import "overseer_labels.js" as Labels

Item {
    id: root
    objectName: "OverseerView"
    focus: true
    Keys.onEscapePressed: function (event) {
        if (root.coreMode || root.cameraMode === "core" || root.coreTransitioning) {
            root.exitCoreFocus()
            event.accepted = true
        }
    }
    Keys.onPressed: function (event) {
        if (event.accepted || root.coreMode || root.cameraMode === "core")
            return
        var step = Math.max(1.5, root.cameraDistance * 0.04)
        var yaw = root.cameraYaw * Math.PI / 180
        var fwdX = -Math.sin(yaw), fwdZ = -Math.cos(yaw)
        var rightX = Math.cos(yaw), rightZ = -Math.sin(yaw)
        var clampT = function (v) { return Math.max(-120, Math.min(120, v)) }
        if (event.key === Qt.Key_W || event.key === Qt.Key_Up) {
            root.cameraMode = "free"
            root.cameraTargetX = clampT(root.cameraTargetX + fwdX * step)
            root.cameraTargetZ = clampT(root.cameraTargetZ + fwdZ * step)
            event.accepted = true
        } else if (event.key === Qt.Key_S || event.key === Qt.Key_Down) {
            root.cameraMode = "free"
            root.cameraTargetX = clampT(root.cameraTargetX - fwdX * step)
            root.cameraTargetZ = clampT(root.cameraTargetZ - fwdZ * step)
            event.accepted = true
        } else if (event.key === Qt.Key_D || event.key === Qt.Key_Right) {
            root.cameraMode = "free"
            root.cameraTargetX = clampT(root.cameraTargetX + rightX * step)
            root.cameraTargetZ = clampT(root.cameraTargetZ + rightZ * step)
            event.accepted = true
        } else if (event.key === Qt.Key_A || event.key === Qt.Key_Left) {
            root.cameraMode = "free"
            root.cameraTargetX = clampT(root.cameraTargetX - rightX * step)
            root.cameraTargetZ = clampT(root.cameraTargetZ - rightZ * step)
            event.accepted = true
        } else if (event.key === Qt.Key_R) {
            root.cameraYaw = 0
            root.fitSwarm()
            event.accepted = true
        }
    }
    readonly property alias sceneView: view
    readonly property alias sceneCam: cam
    readonly property alias unitTexData: swarmNode.unitTexData
    readonly property alias strandTexData: swarmNode.strandTexData

    // Default view: camera at 126.4 m (barrier 38), k = perimeter / 44 so
    // k stays 1 at the Pass F picket line. Target and pitch stay (0, -6, -3)
    // and 31.6864 deg.
    readonly property real specPitchDeg: 31.6864
    readonly property real specDistance: 126.4
    property real overviewDistance: 126.4
    property string overviewKey: ""
    // Wheel position in notches from the default frame. The first
    // easeNotches notches ease distance and pitch from the default frame onto
    // the approved curve at its 55 deg wide mark; past that the curve applies.
    readonly property real easeNotches: 3
    readonly property real easeJoinDistance: 107.52
    property real zoomZ: 0
    property real cameraDistance: 126.4
    property real cameraPitch: 31.6864
    property real cameraYaw: 0
    property real cameraTargetX: 0
    property real cameraTargetY: -6
    property real cameraTargetZ: -3
    property real wheelPivotX: 0
    property real wheelPivotY: 0
    property real wheelPivotZ: 0
    property bool wheelPivotLive: false
    property var unitPositions: ({})
    property int particleBudget: 520
    property real sceneTime: 0
    property var entryPool: []
    property var liveByKey: ({})
    property int liveEntryCount: 0
    property int pooledEntryCount: 0
    property int totalEntryCount: 0
    property real entryMs: 0
    property bool entryPlaying: false
    property bool reducedMotion: false
    property bool reversing: false
    property real edge: 0
    property real fill: 0
    property real reveal: 0
    property real moteFlight: 0
    property bool inputLive: false
    property int budgetTris: 0
    property int budgetDrawCalls: 0
    property int unitDrawCalls: 0
    property var lodCounts: [0, 0, 0]
    property var meshTris: ({ "0": 47140, "1": 14480, "2": 1852 })
    readonly property var strandsByLod: [19, 13, 10]
    property var lists: ({})
    property var descriptors: []
    property var mergedLists: ({})
    property var mergedDescriptors: []
    property var mergedCounts: ({})
    property var particleList: null
    property var conduitList: null
    property var conduitSpecs: []
    property var unitAnimSpecs: []
    // Idle lane units: one spec per unit (its entries, orbit, apply time). The
    // view moves them along their lane, so the host sends a frame only when
    // something else changes.
    property var unitOrbitSpecs: []
    property var orbitEntries: ({})
    property var liveCounts: ({})
    onSceneTimeChanged: root.stepConduits()
    property var hudPills: ({})
    property var swarmRows: []
    property var inspectorCard: ({})
    property var hudLogs: []
    property var replayTicks: []
    // Set by the host each poll from token_meter; 0 hides the readout.
    property int tokRate: 0
    onTokRateChanged: orbEnergy = Math.max(0.3, Math.min(1.0, 0.3 + 0.7 * tokRate / 60.0))
    property var collapsedGroups: []
    property string selectedUnitId: ""
    property string cameraMode: "overview"
    property int placementFrameId: 0
    property var instanceRecords: ({})
    // Per unit: open-fetch reach pairs now and before, and the sceneTime the
    // count changed, so the vertex shader eases the reach with no CPU per frame.
    property var reachState: ({})
    property var reachNext: ({})
    // Glyph trails: one instance per glyph, rebuilt only when the set of live
    // trails changes. Births are sceneTime so the shader runs the flow.
    property var glyphList: null
    property var glyphTrailBirth: ({})
    property string glyphTrailKey: ""
    property int glyphCount: 0
    property string glyphFontFamily: "Space Mono"
    property int orbLabelComputeCount: 0
    property var orbOrnamentPositions: []
    property var orbOrnamentNormals: []
    property var orbOrnamentColors: []
    property var orbOrnamentUvs: []
    property var orbOrnamentIndexes: []
    property string orbOrnamentKey: ""
    property var starPositions: []
    property var starColors: []
    property var starUv0s: []
    property var starUv1s: []
    property var starIndexes: []
    // Caste bands (BAND-SPEC.md): lane guides rebuild only when a band's
    // lane count or radius changes; the perimeter follows the Harvester band.
    property var bandSpecs: []
    property string bandKey: ""
    property var bandGuidePositions: []
    property var bandGuideColors: []
    property real perimeterRadius: 44.0
    property var fieldEdgePoints: []
    property var barrierSpec: ({ cx: 0, cy: 0.5, cz: 0, a: 38, h: 13 })
    property bool egressMuted: false
    property bool orbHovered: false
    property var gateList: []
    property var harvestLinks: []
    property int _gateUniformTick: 0
    property var gateFramePositions: []
    property var gateFrameIndexes: []
    property var gateBladePositions: []
    property var gateBladeIndexes: []
    property var gatePortalPositions: []
    property var gatePortalIndexes: []
    property var gateLockPositions: []
    property var gateLockIndexes: []
    property var linkPositions: []
    property var linkIndexes: []
    property var linkGlowPositions: []
    property var linkGlowIndexes: []
    property var linkColors: []
    property string swarmGroupBy: "caste"
    property string swarmSearch: ""
    property string logFilter: "all"
    property string logQuery: ""
    property bool logRepeats: true
    property string missionMode: "multi"
    property string missionQuery: ""
    property string hudStatusLine: "hive live · all local · sending out blocked"
    property var sourceLabelSpecs: []
    property var sourceLabelScreen: []
    property string sourceLabelKey: ""
    onWidthChanged: {
        updateOverview()
        projectSourceLabels()
    }
    onHeightChanged: {
        updateOverview()
        projectSourceLabels()
    }
    onShowInspectorChanged: updateOverview()
    onCoreModeChanged: {
        bandKey = ""
        applyBands(bandSpecs, perimeterRadius)
        projectOrbLabels()
    }
    onLaneCoreMulChanged: {
        bandKey = ""
        applyBands(bandSpecs, perimeterRadius)
    }
    property string hudCommandStatus: ""
    property string lastHudCommand: ""
    property var lastHudPayload: ({})
    readonly property var casteIds: ["warden", "stalker", "harvester", "sanitizer", "tripwire"]
    readonly property var casteColors: ({
        warden: "#a78bfa", stalker: "#e879f9", harvester: "#8fd3ff",
        sanitizer: "#f2c56b", tripwire: "#7ee0c8"
    })
    // Eye lenses in caste colour (GAP.md item 1). A fetching Harvester's eyes
    // (#2fc4ff) and red engaged eyes come per instance from the runtime.
    readonly property var lensColors: ({
        warden: "#a473f0", stalker: "#e879f9", harvester: "#8fd3ff",
        sanitizer: "#f2c56b", tripwire: "#7ee0c8"
    })
    // Pass A look constants (GAP.md items 1, 4, 8, 9).
    readonly property int msaaSamples: 1
    readonly property int glowLevels: 3
    readonly property real glowThreshold: 1.0
    readonly property real eyeEmission: 2.4
    readonly property real eyeMinPx: 2.4
    readonly property real laneEdgeEmission: 0.28
    readonly property real laneMidEmission: 0.16
    readonly property real laneCoreMul: coreMode ? 0.35 : 1.0
    readonly property color skyColor: "#010103"
    readonly property color fogColor: "#120a1d"
    readonly property real fogNear: 40
    readonly property real fogFar: 110
    readonly property color hullColor: "#40345f"
    readonly property real perimeterLevel: 0.52
    readonly property color perimeterColor: Qt.rgba(0x7e / 255 * perimeterLevel, 0xe0 / 255 * perimeterLevel, 0xc8 / 255 * perimeterLevel, 1)
    readonly property var starLayers: [
        { count: 450, from: Qt.vector3d(-260, -70, -260), to: Qt.vector3d(260, -18, 120), px0: 1.0, px1: 1.8, rate: 0.35, seed: 11 },
        { count: 400, from: Qt.vector3d(-320, -20, -330), to: Qt.vector3d(320, 120, -150), px0: 1.0, px1: 2.4, rate: 0.6, seed: 23 },
        { count: 150, from: Qt.vector3d(-120, 18, -40), to: Qt.vector3d(120, 60, 60), px0: 1.8, px1: 3.0, rate: 1.0, seed: 37 }
    ]
    // The host sets paused when the Sentinels window is hidden or closed so
    // FrameAnimation does not keep running under generation with no view.
    property bool paused: true
    readonly property bool viewOnScreen: visible && !paused
    property real hiveActivity: 0
    property real hiveActivityShown: 0
    property real starDrift: 0
    property real orbEnergy: 0.3
    property real orbEnergyShown: 0.3
    readonly property real orbRadius: 2.6
    readonly property vector3d orbCentre: Qt.vector3d(0, 1.6 + Math.min(0.06, 0.02 * toolsCount), 0)
    readonly property real orbCoreGain: 0.78
    readonly property real orbCoreFloor: 0.5
    readonly property real orbCoreSoftPow: 1.6
    readonly property real orbCoreTightPow: 16.0
    readonly property real orbCoreTightMix: 0.7
    readonly property real orbFilamentGain: 0.85
    property real orbShellGain: 0.75 * (1.0 + 0.20 * Math.min(memoryCount, 24) / 24.0)
    readonly property real orbShellBody: 0.06
    readonly property real orbPulseShellGain: 0.6
    readonly property real orbShellPower: 3.0
    readonly property real memoryRingRadius: 4.03
    readonly property real toolsRingRadius: 4.68
    readonly property real resultsRingAuthored: 5.98
    readonly property real memoryBeadRadius: 0.05
    readonly property real toolsBeadRadius: 0.10
    readonly property real memPhase: 0.1
    readonly property real toolPhase: 0.35
    readonly property real ringMinPx: 1.25
    readonly property real ringBackGain: 0.5
    readonly property real filTube: 0.0065
    readonly property real filMinPx: 1.0
    property real orbSpinAngle: 0
    property int memoryCount: 0
    property string memoryLabel: "Memory · 0 from last chat"
    property int toolsCount: 0
    property string toolsLabel: "Tools 0 running"
    property var orbTools: []
    property var orbResults: []
    property real resultsRadius: 5.98
    property real resultsFade: 1.0
    property var toolsLitArc: Qt.vector3d(0, 0, 2)
    property var orbImpact: Qt.vector4d(0, 1, 0, -1)
    property real pulseScale: 1.0
    property real pulseGain: 0
    property real memorySpin: 0
    property real toolsSpin: 0
    property bool coreMode: false
    property bool coreTransitioning: false
    property real coreEaseU: 0
    readonly property real coreToneU: coreTransitioning ? (coreEaseIntent === "enter" ? coreEaseU : 1 - coreEaseU) : (coreMode ? 1 : 0)
    property real coreEaseFromD: 126.4
    property real coreEaseFromPitch: 31.6864
    property real coreEaseFromX: 0
    property real coreEaseFromY: -6
    property real coreEaseFromZ: -3
    property real coreEaseToD: 15
    property real coreEaseToPitch: 22
    property real coreEaseToX: 0
    property real coreEaseToY: 1.6
    property real coreEaseToZ: 0
    property string coreEaseIntent: ""
    readonly property real coreFocusPitch: 22.0
    readonly property real coreFocusMinDistance: 10.0
    readonly property real coreFocusMaxDistance: 24.0
    readonly property vector3d lightKeyDir: {
        var x = -40 * Math.PI / 180, y = 30 * Math.PI / 180
        var vy = Math.sin(x), vz = -Math.cos(x)
        var d = Qt.vector3d(vz * Math.sin(y), vy, vz * Math.cos(y))
        return Qt.vector3d(-d.x, -d.y, -d.z)
    }
    readonly property vector3d lightFillDir: {
        var x = -15 * Math.PI / 180, y = -120 * Math.PI / 180
        var vy = Math.sin(x), vz = -Math.cos(x)
        var d = Qt.vector3d(vz * Math.sin(y), vy, vz * Math.cos(y))
        return Qt.vector3d(-d.x, -d.y, -d.z)
    }
    property string hudSansFamily: "Zen Kaku Gothic New"
    property var sourceNodeSpecs: []
    property var sourceList: sourceInstanceList
    property var memoryBeadList: memoryBeadInstanceList
    property var toolBeadList: toolBeadInstanceList
    property var gateFrameList: gateFrameInstanceList
    property var gateBladeList: gateBladeInstanceList
    property var gatePortalList: gatePortalInstanceList
    property var gateLockList: gateLockInstanceList
    property var mergedHead0: mergedHead0List
    property var mergedHead1: mergedHead1List
    property var mergedHead2: mergedHead2List
    property var tentacleLists: ({
        "0": tentacleLod0List,
        "1": tentacleLod1List,
        "2": tentacleLod2List
    })
    property var tentacleCounts: ({})
    property int budgetFileTris: 0
    property bool unitFocused: false
    readonly property bool showInspector: !inspectorShouldHide()
    readonly property real hudHeaderH: 72
    readonly property real hudDispatchH: 48 + 20 + 12
    property var tentacleUnitState: ({})
    property var orbLabelScreen: []
    property string orbLabelKey: ""
    property real pulsePhase: 0
    property var orbLabelBlocks: []
    property var orbLeaders: []
    property var orbDots: []
    property var orbChips: []
    property var orbGlyphs: []
    readonly property int ringSegments: 96
    readonly property int ringTubeSegments: 8

    InstanceList { id: sourceInstanceList }
    InstanceList { id: memoryBeadInstanceList }
    InstanceList { id: toolBeadInstanceList }
    InstanceList { id: gateFrameInstanceList }
    InstanceList { id: gateBladeInstanceList }
    InstanceList { id: gatePortalInstanceList }
    InstanceList { id: gateLockInstanceList }
    InstanceList { id: tentacleLod0List }
    InstanceList { id: tentacleLod1List }
    InstanceList { id: tentacleLod2List }
    InstanceList { id: mergedHead0List }
    InstanceList { id: mergedHead1List }
    InstanceList { id: mergedHead2List }
    TextMetrics { id: labelMetrics }

    function acquireEntry() {
        var pool = entryPool || []
        if (pool.length > 0) {
            var reused = pool.pop()
            entryPool = pool
            return reused
        }
        return Qt.createQmlObject("import QtQuick3D; InstanceListEntry {}", root)
    }
    function createInstanceList() { return Qt.createQmlObject("import QtQuick3D; InstanceList {}", root) }
    function stopCoreEaseAnim() {
        if (typeof coreEaseAnim !== "undefined")
            coreEaseAnim.stop()
    }
    function restartCoreEaseAnim() {
        coreEaseAnim.stop()
        coreEaseAnim.start()
    }
    function startEntry(reduced) {
        reducedMotion = !!reduced
        reversing = false
        entryMs = 0
        entryPlaying = true
        entryAnim.duration = reducedMotion ? 200 : 1600
        entryAnim.from = 0
        entryAnim.to = entryAnim.duration
        entryAnim.restart()
    }
    function startExit(reduced) {
        reversing = true
        reducedMotion = !!reduced
        entryPlaying = true
        entryAnim.duration = reducedMotion ? 200 : 500
        entryAnim.from = entryMs
        entryAnim.to = 0
        entryAnim.restart()
    }
    function inspectorShouldHide() { return !selectedUnitId }
    function selectUnit(unitId) {
        selectedUnitId = unitId || ""
        if (cameraMode === "ease")
            cameraMode = "follow"
        if (!selectedUnitId)
            unitFocused = false
        syncCameraTargetFromSelection()
    }
    function measureText(text, family, px) {
        labelMetrics.font.family = family
        labelMetrics.font.pixelSize = px
        labelMetrics.text = text || ""
        return { w: labelMetrics.advanceWidth, h: Math.max(px + 3, labelMetrics.height) }
    }

    function applyFrame(frame) { Inst.applyFrame(root, frame) }
    function applyUnits(units) { Inst.applyUnits(root, units) }
    function applyHud(hud) { Inst.applyHud(root, hud) }
    function rememberUnitPositions(buckets) { Inst.rememberUnitPositions(root, buckets) }
    function _bucketize(units) { return Inst._bucketize(root, units) }
    function releaseEntry(entry) { Inst.releaseEntry(root, entry) }
    function releaseList(key, lst) { Inst.releaseList(root, key, lst) }
    function releaseAllLists() { Inst.releaseAllLists(root) }
    function finiteNum(v, fallback) { return Inst.finiteNum(v, fallback) }
    function finiteCoord(v, fallback) { return Inst.finiteCoord(v, fallback) }
    function fillUnitEntry(row, caste, key, recs) { return Inst.fillUnitEntry(root, row, caste, key, recs) }
    function applyGlyphTrails(trails) { Inst.applyGlyphTrails(root, trails) }
    function bandPoint(band, lane, theta) { return Inst.bandPoint(band, lane, theta) }
    function applyBands(bands, perimeter) { Inst.applyBands(root, bands, perimeter) }
    function reachSlot(uid, reach) { return Inst.reachSlot(root, uid, reach) }
    function recountEntries(live) { Inst.recountEntries(root, live) }
    function ensureLists() { Inst.ensureLists(root) }
    function mergeUnitDraws() { return Inst.mergeUnitDraws(root) }
    function setParticles(rows) { Inst.setParticles(root, rows) }
    function evalConduitSpec(spec, tSec) { return Inst.evalConduitSpec(spec, tSec) }
    function fillConduitEntries(specs) { return Inst.fillConduitEntries(root, specs) }
    function stepConduits() { Inst.stepConduits(root) }
    function stepOrbits() { Inst.stepOrbits(root) }
    function stepUnits(dt) { Inst.stepUnits(root, dt) }
    function liveEntryCountFromLists() { return Inst.liveEntryCountFromLists(root) }

    function updateResultsOrbit() { Mesh.updateResultsOrbit(root) }
    function rebuildOrbOrnaments() { Mesh.rebuildOrbOrnaments(root) }
    function buildStarMesh() { Mesh.buildStarMesh(root) }
    function updateBeadScales() { Mesh.updateBeadScales(root) }
    function linearVec(hex) { return Mesh.linearVec(hex) }
    function blenderTilt(tx, ty) { return Mesh.blenderTilt(tx, ty) }
    function applyOrb(orb) { Mesh.applyOrb(root, orb) }
    function fillSourceEntries(rows) { Mesh.fillSourceEntries(root, rows) }
    function _gateV(i) { return Mesh._gateV(root, i) }
    function _gateC(i) { return Mesh._gateC(root, i) }
    function fillBeadEntries() { Mesh.fillBeadEntries(root) }
    function fillGateInstances() { Mesh.fillGateInstances(root) }
    function _linkPxRadius(world) { return Mesh._linkPxRadius(root, world) }
    function cameraForward() { return Mesh.cameraForward(root) }
    function rebuildLinkMesh() { Mesh.rebuildLinkMesh(root) }
    function fillEyeGlints() { Mesh.fillEyeGlints(root) }
    function ringPositions(radius, tube) { return Mesh.ringPositions(root, radius, tube) }
    function ringNormals(radius, tube) { return Mesh.ringNormals(root, radius, tube) }
    function ringIndexes() { return Mesh.ringIndexes(root) }

    function eyeData(color, eyeMul) { return Tent.eyeData(color, eyeMul) }
    function casteData(caste, eyeMul) { return Tent.casteData(root, caste, eyeMul) }
    function fillTentacleEntries(recs) { Tent.fillTentacleEntries(root, recs) }
    function qFromYaw(deg) { return Tent.qFromYaw(deg) }
    function qrot(q, v) { return Tent.qrot(q, v) }
    function qinv(q) { return Tent.qinv(q) }
    function worldToLocal(world, pos, q, scale) { return Tent.worldToLocal(world, pos, q, scale) }
    function inOutCubic(t) { return Tent.inOutCubic(t) }
    function easeToward(cur, target, dt, duration) { return Tent.easeToward(cur, target, dt, duration) }
    function stepTentacleWeights(dt) { Tent.stepTentacleWeights(root, dt) }
    function unitTexRows() { return Tent.unitTexRows(root) }
    function refreshUnitTex() { Tent.refreshUnitTex(root) }
    function refreshCurves() { refreshUnitTex() }

    function pitchDeg(distance) { return Cam.pitchDeg(distance) }
    function framingName() { return Cam.framingName(root) }
    function cameraEvidence() { return Cam.cameraEvidence(root) }
    function setCameraTarget(x, y, z) { Cam.setCameraTarget(root, x, y, z) }
    function setWheelPivot(x, y, z) { Cam.setWheelPivot(root, x, y, z) }
    function clearWheelPivot() { Cam.clearWheelPivot(root) }
    function readRowPos(row) { return Cam.readRowPos(row) }
    function unitPositionOf(unitId) { return Cam.unitPositionOf(root, unitId) }
    function syncCameraTargetFromSelection() { return Cam.syncCameraTargetFromSelection(root) }
    function applyOverview() { Cam.applyOverview(root) }
    function showOverview() { Cam.showOverview(root) }
    function fieldMax(theta) { return Cam.fieldMax(root, theta) }
    function overviewPoints() { return Cam.overviewPoints(root) }
    function overviewProject(world, d, pitchDegValue) { return Cam.overviewProject(root, world, d, pitchDegValue) }
    function overviewFits(d, pts, free) { return Cam.overviewFits(root, d, pts, free) }
    function updateOverview() { Cam.updateOverview(root) }
    function easeJoin() { return Cam.easeJoin(root) }
    function zoomPose(z) { return Cam.zoomPose(root, z) }
    function zoomZFor(d) { return Cam.zoomZFor(root, d) }
    function sourceSpecKey() { return Cam.sourceSpecKey(root) }
    function focusSelectedUnit() { return Cam.focusSelectedUnit(root) }
    function fitSwarm() { Cam.fitSwarm(root) }
    function freeViewportRect() { return Cam.freeViewportRect(root) }
    function freeViewportShift() { return Cam.freeViewportShift(root) }
    function lensShiftOffset() { return Cam.lensShiftOffset(root) }
    function lensShiftFor(d, pitchDegValue) { return Cam.lensShiftFor(root, d, pitchDegValue) }
    function pxAngle() { return Cam.pxAngle(root) }
    function cameraDirection() { return Cam.cameraDirection(root) }
    function cameraWorldPos() { return Cam.cameraWorldPos(root) }
    function eulerRotate(tilt, spinYDeg, local) { return Cam.eulerRotate(tilt, spinYDeg, local) }
    function memoryTiltEuler() { return Cam.memoryTiltEuler() }
    function toolsTiltEuler() { return Cam.toolsTiltEuler() }
    function resultsTiltEuler() { return Cam.resultsTiltEuler() }
    function ringWorld(tilt, spinYDeg, radius, angle) { return Cam.ringWorld(root, tilt, spinYDeg, radius, angle) }
    function coreFocusDistance() { return Cam.coreFocusDistance(root) }
    function applyCorePose(d) { Cam.applyCorePose(root, d) }
    function snapOutOfCore() { Cam.snapOutOfCore(root) }
    function finishCoreEase() { Cam.finishCoreEase(root) }
    function applyCoreEase(u) { Cam.applyCoreEase(root, u) }
    function beginCoreEase(intent, toD, toPitch, toX, toY, toZ, immediate) { Cam.beginCoreEase(root, intent, toD, toPitch, toX, toY, toZ, immediate) }
    function enterCoreFocus(immediate) { return Cam.enterCoreFocus(root, immediate) }
    function exitCoreFocus(immediate) { return Cam.exitCoreFocus(root, immediate) }
    function orbPickHitsCore(hit) { return Cam.orbPickHitsCore(hit) }
    function applyWheel(notches) { return Cam.applyWheel(root, notches) }
    function _tryMapFrom3DScene(world) { return Cam._tryMapFrom3DScene(root, world) }
    function frameDump() { return Cam.frameDump(root) }
    function cameraEvidenceLabel() { return Cam.cameraEvidenceLabel(root) }

    function projectSourceLabels() { Labels.projectSourceLabels(root) }
    function hudKeepOut() { return Labels.hudKeepOut(root) }
    function rectHitsCircle(r, c, rad) { return Labels.rectHitsCircle(r, c, rad) }
    function rectHitsRect(a, b, pad) { return Labels.rectHitsRect(a, b, pad) }
    function labelFree(r, keep, cx, cy, rects, beads) { return Labels.labelFree(r, keep, cx, cy, rects, beads) }
    function ringScreenPoints(tilt, radius, n, spinDeg) { return Labels.ringScreenPoints(root, tilt, radius, n, spinDeg) }
    function shellScreen() { return Labels.shellScreen(root) }
    function ellipsize(text, maxGlyphs) { return Labels.ellipsize(text, maxGlyphs) }
    function projectOrbLabels() { Labels.projectOrbLabels(root) }
    function layoutResultTitles(titles, rp, shell, rects, beads, obst, glyphs) { Labels.layoutResultTitles(root, titles, rp, shell, rects, beads, obst, glyphs) }

    Component.onCompleted: {
        ensureLists()
        buildStarMesh()
        rebuildOrbOrnaments()
        updateOverview()
    }

    FrameAnimation {
        running: root.viewOnScreen
        onTriggered: {
            if (!root.viewOnScreen)
                return
            // A hitch should not catch up a huge spin or layout step.
            var dt = Math.min(frameTime, 0.05)
            root.sceneTime += dt
            root.stepUnits(dt)
            // Ease activity over about 0.5 s, then drift the star layers with it.
            var k = Math.min(1, dt / 0.5)
            root.hiveActivityShown += (root.hiveActivity - root.hiveActivityShown) * k
            root.starDrift += dt * (0.25 + 2.75 * root.hiveActivityShown)
            root.orbEnergyShown += (root.orbEnergy - root.orbEnergyShown) * k
            var spinT = root.tokRate > 0 ? 8.0 : 20.0
            root.orbSpinAngle += dt * (2.0 * Math.PI / spinT)
            root.memorySpin += dt * 6.0
            if (root.toolsCount > 0)
                root.toolsSpin += dt * 30.0
            if (root.tokRate > 0) {
                root.pulsePhase += dt / 0.6
                if (root.pulsePhase >= 1.0)
                    root.pulsePhase -= Math.floor(root.pulsePhase)
                root.pulseScale = 1.0 + 0.06 * root.pulsePhase
                root.pulseGain = (1.0 - root.pulsePhase) * root.orbEnergyShown
            } else {
                root.pulsePhase = 0
                root.pulseScale = 1
                root.pulseGain = 0
            }
            root.stepTentacleWeights(dt)
            root.projectOrbLabels()
            root.refreshUnitTex()
            if (root.toolsCount > 0)
                root.fillBeadEntries()
            root.fillEyeGlints()
            if ((root.harvestLinks || []).length)
                root.rebuildLinkMesh()
        }
    }

    NumberAnimation on entryMs {
        id: entryAnim
        from: 0
        to: 1600
        duration: 1600
        running: false
        onFinished: root.entryPlaying = false
    }

    NumberAnimation {
        id: coreEaseAnim
        target: root
        property: "coreEaseU"
        from: 0
        to: 1
        duration: 900
        easing.type: Easing.InOutCubic
        running: false
        onFinished: root.finishCoreEase()
    }

    onCoreEaseUChanged: {
        if (root.coreTransitioning)
            root.applyCoreEase(root.coreEaseU)
    }

    Rectangle {
        id: backdrop
        objectName: "overseerBackdrop"
        anchors.fill: parent
        color: "#0b0714"
        z: -1
    }

    Rectangle {
        id: fillPlate
        objectName: "overseerFillPlate"
        anchors.fill: parent
        color: "#0b0714"
        // Opaque while View3D.reveal is 0 so the QQuickWidget cannot
        // show its default white clear through a transparent scene.
        opacity: Math.max(root.fill, 1.0 - root.reveal)
        radius: 28
        z: 0
    }

    View3D {
        id: view
        objectName: "OverseerView3D"
        anchors.fill: parent
        camera: cam
        opacity: Math.max(0, Math.min(1, root.reveal))
        z: 1
        WheelHandler {
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: function (event) {
                var notches = -event.angleDelta.y / 120
                root.applyWheel(notches)
                event.accepted = true
            }
        }
        DragHandler {
            id: orbitDrag
            acceptedButtons: Qt.LeftButton
            target: null
            property real _lastX: 0
            property real _lastY: 0
            onActiveChanged: {
                if (active) {
                    _lastX = translation.x
                    _lastY = translation.y
                }
            }
            onTranslationChanged: {
                if (!active || root.coreMode || root.cameraMode === "core")
                    return
                var dx = translation.x - _lastX
                var dy = translation.y - _lastY
                _lastX = translation.x
                _lastY = translation.y
                root.cameraMode = "free"
                root.cameraYaw = root.cameraYaw - dx * 0.35
                root.cameraPitch = Math.max(8.0, Math.min(84.0, root.cameraPitch + dy * 0.28))
            }
        }
        DragHandler {
            id: panDrag
            acceptedButtons: Qt.RightButton | Qt.MiddleButton
            target: null
            property real _lastX: 0
            property real _lastY: 0
            onActiveChanged: {
                if (active) {
                    _lastX = translation.x
                    _lastY = translation.y
                }
            }
            onTranslationChanged: {
                if (!active || root.coreMode || root.cameraMode === "core")
                    return
                var dx = translation.x - _lastX
                var dy = translation.y - _lastY
                _lastX = translation.x
                _lastY = translation.y
                var scale = Math.max(0.05, root.cameraDistance * 0.0022)
                var yaw = root.cameraYaw * Math.PI / 180
                var rightX = Math.cos(yaw), rightZ = -Math.sin(yaw)
                var fwdX = -Math.sin(yaw), fwdZ = -Math.cos(yaw)
                root.cameraMode = "free"
                root.cameraTargetX = Math.max(-120, Math.min(120, root.cameraTargetX - rightX * dx * scale + fwdX * dy * scale))
                root.cameraTargetZ = Math.max(-120, Math.min(120, root.cameraTargetZ - rightZ * dx * scale + fwdZ * dy * scale))
            }
        }
        TapHandler {
            acceptedButtons: Qt.LeftButton
            grabPermissions: PointerHandler.CanTakeOverFromItems | PointerHandler.ApprovesTakeOverByAnything
            onTapped: function (event, button) {
                var pt = event.position
                var hit = view.pick(pt.x, pt.y)
                var obj = hit ? hit.objectHit : null
                if (obj && root.orbPickHitsCore(obj)) {
                    if (!root.coreMode)
                        root.enterCoreFocus()
                    event.accepted = true
                }
            }
        }
        HoverHandler {
            onPointChanged: function () {
                var pt = point.position
                var hit = view.pick(pt.x, pt.y)
                var obj = hit ? hit.objectHit : null
                var hov = !!(obj && root.orbPickHitsCore && root.orbPickHitsCore(obj))
                if (hov !== root.orbHovered) {
                    root.orbHovered = hov
                    root.projectOrbLabels()
                }
            }
            onHoveredChanged: function () {
                if (!hovered && root.orbHovered) {
                    root.orbHovered = false
                    root.projectOrbLabels()
                }
            }
        }
        environment: SceneEnvironment {
            objectName: "overseerEnvironment"
            backgroundMode: SceneEnvironment.Color
            clearColor: root.skyColor
            // OverseerBloom's last pass runs the Filmic tonemap.
            tonemapMode: SceneEnvironment.TonemapModeNone
            antialiasingMode: root.msaaSamples > 1 ? SceneEnvironment.MSAA : SceneEnvironment.NoAA
            antialiasingQuality: root.msaaSamples >= 8 ? SceneEnvironment.VeryHigh
                                 : (root.msaaSamples >= 4 ? SceneEnvironment.High : SceneEnvironment.Medium)
            // Bloom: only HDR values over the threshold (eyes, beams, source
            // cores) glow; hulls, lanes and the perimeter stay under it.
            effects: [overseerBloom]
            fog: Fog {
                enabled: true
                color: root.fogColor
                density: 0.6
                depthEnabled: true
                depthNear: root.fogNear
                depthFar: root.fogFar
            }
        }

        OverseerBloom {
            id: overseerBloom
            objectName: "overseerBloom"
            levels: root.glowLevels
            uThreshold: root.glowThreshold
            uExposure: 1.0 + (0.85 - 1.0) * root.coreToneU
            uIntensity: 1.4 + (1.0 - 1.4) * root.coreToneU
            uKnee: 0.86 + (0.65 - 0.86) * root.coreToneU
        }

        PerspectiveCamera {
            id: cam
            clipNear: 1.0
            fieldOfView: 35
            fieldOfViewOrientation: PerspectiveCamera.Vertical
            position: {
                const d = root.cameraDistance
                const pitch = root.cameraPitch * Math.PI / 180
                const yaw = root.cameraYaw * Math.PI / 180
                const horiz = Math.cos(pitch) * d
                const sh = root.lensShiftOffset()
                return Qt.vector3d(
                    root.cameraTargetX + Math.sin(yaw) * horiz + sh.x,
                    root.cameraTargetY + Math.sin(pitch) * d + sh.y,
                    root.cameraTargetZ + Math.cos(yaw) * horiz + sh.z
                )
            }
            eulerRotation.x: -root.cameraPitch
            eulerRotation.y: root.cameraYaw
            eulerRotation.z: 0
            onPositionChanged: root.projectSourceLabels()
            onEulerRotationChanged: root.projectSourceLabels()
        }

        DirectionalLight { eulerRotation.x: -40; eulerRotation.y: 30; brightness: 1.0 }
        DirectionalLight { eulerRotation.x: -15; eulerRotation.y: -120; brightness: 0.35 }

        OverseerCoreNode { owner: root; viewportHeight: view.height }
        OverseerFieldNode { owner: root; viewportWidth: view.width; viewportHeight: view.height }
        OverseerSwarmNode { id: swarmNode; owner: root; viewportHeight: view.height }
    }

    Rectangle {
        id: edgeStroke
        anchors.fill: parent
        color: "transparent"
        radius: 28
        border.color: "#a78bfa"
        border.width: 2
        opacity: 0.75 * root.edge
        z: 2
        transform: Scale {
            origin.x: edgeStroke.width - 46
            origin.y: 48
            xScale: 0.2 + 0.8 * root.edge
            yScale: 0.2 + 0.8 * root.edge
        }
    }

    // Fixed harvest source labels at the scene edge (projected from 3D),
    // kept as direct children of root for childItems() callers.
    Repeater {
        model: root.sourceLabelScreen.length
        delegate: Column {
            id: srcLabel
            required property int index
            readonly property var row: root.sourceLabelScreen[index] || ({})
            objectName: "OverseerSourceLabel_" + (row.id || index)
            visible: !!row.visible
            x: (row.sx || 0) - width * 0.5
            y: (row.sy || 0) + 14
            z: 2
            spacing: 1
            Accessible.role: Accessible.StaticText
            Accessible.name: (row.label || "") + ", " + stateText.text
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: srcLabel.row.label || ""
                color: "#e8dcfb"
                font.pixelSize: 20
                font.bold: true
                style: Text.Outline
                styleColor: "#0b0714"
            }
            Text {
                id: stateText
                anchors.horizontalCenter: parent.horizontalCenter
                text: srcLabel.row.status || (srcLabel.row.hot ? "fetching" : "idle")
                color: "#8fd3ff"
                opacity: srcLabel.row.hot ? 1.0 : 0.75
                font.pixelSize: 15
                style: Text.Outline
                styleColor: "#0b0714"
            }
        }
    }

    OverseerOrbOverlays { owner: root }
    OverseerCloseMote { flight: root.moteFlight }

    OverseerHud {
        id: chrome
        objectName: "OverseerHud"
        z: 3
        visible: root.reveal > 0.35 || root.inputLive
        pills: root.hudPills
        swarmRows: root.swarmRows
        inspector: root.inspectorCard
        logs: root.hudLogs
        replayTicks: root.replayTicks
        tokRate: root.tokRate
        coreMode: root.coreMode
        logRepeats: root.logRepeats
        inspectorOpen: root.showInspector
        selectedUnitId: root.selectedUnitId
        unitFocused: root.unitFocused
        groupBy: root.swarmGroupBy
        statusLine: root.hudStatusLine
        commandStatus: root.hudCommandStatus
        missionMode: root.missionMode
        missionQuery: root.missionQuery
        onSearchEdited: function (text) { root.swarmSearch = text }
        onGroupModeChosen: function (mode) { root.swarmGroupBy = mode }
        onHeaderToggled: function (key) {
            var next = root.collapsedGroups ? root.collapsedGroups.slice() : []
            var at = next.indexOf(key)
            if (at >= 0)
                next.splice(at, 1)
            else
                next.push(key)
            root.collapsedGroups = next
        }
        onUnitChosen: function (unitId) { root.selectUnit(unitId) }
        onLogFilterChosen: function (name) { root.logFilter = name }
        onLogSearchEdited: function (text) { root.logQuery = text }
        onLogRepeatsChosen: function (on) { root.logRepeats = on }
        onHudCommand: function (name, payload) {
            root.lastHudCommand = name
            root.lastHudPayload = payload
            if (name === "focus" && payload && payload.unit_id) {
                root.selectUnit(payload.unit_id)
                root.focusSelectedUnit()
            }
            if (name === "fit_swarm" || name === "fitSwarm")
                root.fitSwarm()
            if (name === "core_focus" || name === "coreFocus")
                root.enterCoreFocus()
            if (name === "exit_core" || name === "exitCore")
                root.exitCoreFocus()
        }
    }

    OverseerCameraDiagnostics { owner: root }
}
