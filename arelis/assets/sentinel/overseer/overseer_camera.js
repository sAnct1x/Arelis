.pragma library

function _finiteNum(v, fallback) {
    var n = Number(v)
    var fb = (fallback === undefined) ? 0 : fallback
    if (n !== n || n === Infinity || n === -Infinity)
        return fb
    return n
}

function pitchDeg(distance) {
    var lo = 6.0
    var hi = 123.2
    var d = Math.max(lo, Math.min(hi, distance))
    var marks = [[6.0, 22.0], [9.0, 22.0], [32.0, 36.0], [107.52, 55.0], [123.2, 55.0]]
    if (d <= marks[0][0])
        return marks[0][1]
    for (var i = 1; i < marks.length; i++) {
        if (d <= marks[i][0]) {
            var d0 = marks[i - 1][0]
            var p0 = marks[i - 1][1]
            var d1 = marks[i][0]
            var p1 = marks[i][1]
            if (d0 <= 0 || d1 <= 0 || d0 === d1)
                return p1
            var u = Math.log(d / d0) / Math.log(d1 / d0)
            return p0 + u * (p1 - p0)
        }
    }
    return marks[marks.length - 1][1]
}

function framingName(root) {
    if (root.cameraMode === "core" || root.coreMode)
        return "core"
    var d = root.cameraDistance
    if (d >= 6.0 && d <= 9.0)
        return "close"
    if (d >= 18.0 && d <= 40.0)
        return "mid"
    if (d > 40.0)
        return "wide"
    return "unclassified"
}

function cameraEvidence(root) {
    return {
        cameraDistance: root.cameraDistance,
        cameraPitch: root.cameraPitch,
        cameraTargetX: root.cameraTargetX,
        cameraTargetY: root.cameraTargetY,
        cameraTargetZ: root.cameraTargetZ,
        selectedUnitId: root.selectedUnitId,
        framing: framingName(root),
        cameraMode: root.cameraMode,
        coreMode: root.coreMode
    }
}

function setCameraTarget(root, x, y, z) {
    root.cameraTargetX = x
    root.cameraTargetY = y
    root.cameraTargetZ = z
}

function setWheelPivot(root, x, y, z) {
    root.wheelPivotX = x
    root.wheelPivotY = y
    root.wheelPivotZ = z
    root.wheelPivotLive = true
}

function clearWheelPivot(root) {
    root.wheelPivotLive = false
}

function readRowPos(row) {
    if (!row)
        return null
    var x = row.x, y = row.y, z = row.z
    if ((x === undefined || x === null) && row.position)
        x = row.position[0]
    if ((y === undefined || y === null) && row.position)
        y = row.position[1]
    if ((z === undefined || z === null) && row.position && row.position.length > 2)
        z = row.position[2]
    if (x === undefined || x === null || y === undefined || y === null)
        return null
    if (z === undefined || z === null)
        z = 0
    x = _finiteNum(x, Number.NaN)
    y = _finiteNum(y, Number.NaN)
    z = _finiteNum(z, Number.NaN)
    if (x !== x || y !== y || z !== z)
        return null
    return { x: x, y: y, z: z }
}

function unitPositionOf(root, unitId) {
    if (!unitId || !root.unitPositions)
        return null
    // A lane unit is where the view has moved it, not where the last frame put it.
    var os = root.orbitEntries ? root.orbitEntries[unitId] : null
    if (os && os.entries.length) {
        var p = os.entries[0].position
        return { x: p.x, y: p.y, z: p.z }
    }
    return root.unitPositions[unitId] || null
}

function syncCameraTargetFromSelection(root) {
    if (root.cameraMode === "fit" || root.cameraMode === "ease" || root.cameraMode === "core" || root.coreMode)
        return false
    var pos = unitPositionOf(root, root.selectedUnitId)
    if (!pos)
        return false
    // Selecting a unit leaves the overview and follows it, as before.
    root.cameraMode = "follow"
    setCameraTarget(root, pos.x, pos.y, pos.z)
    return true
}

// Spec look direction, distance fitted to the free scene area.
function applyOverview(root) {
    var s = root.overviewDistance / root.specDistance
    setCameraTarget(root, 0, -6 * s, -3 * s)
    root.cameraDistance = root.overviewDistance
    root.cameraPitch = root.specPitchDeg
}

function showOverview(root) {
    snapOutOfCore(root)
    root.cameraMode = "overview"
    root.unitFocused = false
    applyOverview(root)
}

// Everything the default view must hold: the perimeter ring, the outer
// band lanes, and each edge source with room for its name under it.
function fieldMax(root, theta) {
    var s_ = Math.sin(theta)
    var pos = Math.max(0.0, s_)
    var neg = Math.max(0.0, -s_)
    var a = _finiteNum((root.barrierSpec && root.barrierSpec.a) || 38, 38)
    return (44.0 + 6.0 * pos * pos - 4.0 * neg * neg) * (a / 32.0)
}

// Field edge at 16 bearings, label-free (Pass F SPEC / camera pullback).
function overviewPoints(root) {
    var pts = []
    var edge = root.fieldEdgePoints || []
    if (edge.length) {
        for (var i = 0; i < edge.length; i++) {
            var e = edge[i]
            pts.push({ p: Qt.vector3d(_finiteNum(e.x, 0), _finiteNum(e.y, 0.02), _finiteNum(e.z, 0)), label: false })
        }
    } else {
        for (var j = 0; j < 16; j++) {
            var a = j / 16 * Math.PI * 2
            var r = fieldMax(root, a)
            pts.push({ p: Qt.vector3d(r * Math.cos(a), 0.02, -r * Math.sin(a)), label: false })
        }
    }
    return pts
}

// Screen position of a scene point for a camera at distance d and pitch
// pitchDegValue on the overview target, with the HUD lens shift. Same
// maths as the PerspectiveCamera binding (35 deg vertical FOV).
function overviewProject(root, world, d, pitchDegValue) {
    var w = Math.max(1, root.width)
    var h = Math.max(1, root.height)
    var p = pitchDegValue * Math.PI / 180
    var s = d / root.specDistance
    var sh = lensShiftFor(root, d, pitchDegValue)
    var cx = sh.x
    var cy = -6 * s + Math.sin(p) * d + sh.y
    var cz = -3 * s + Math.cos(p) * d + sh.z
    var vx = world.x - cx
    var vy = world.y - cy
    var vz = world.z - cz
    var depth = -(vy * Math.sin(p) + vz * Math.cos(p))
    var up = vy * Math.cos(p) - vz * Math.sin(p)
    if (depth <= 0.1)
        return null
    var t = Math.tan(35 * Math.PI / 360)
    return {
        x: w / 2 + vx / (depth * t * (w / h)) * (w / 2),
        y: h / 2 - up / (depth * t) * (h / 2)
    }
}

function overviewFits(root, d, pts, free) {
    for (var i = 0; i < pts.length; i++) {
        var m = overviewProject(root, pts[i].p, d, root.specPitchDeg)
        if (!m)
            return false
        // Field-edge points use an 8 px margin; labelled points keep room for a name.
        var hx = pts[i].label ? 64 : 8
        var top = pts[i].label ? 14 : 8
        var below = pts[i].label ? 64 : 8
        if (m.x - hx < free.x || m.x + hx > free.x + free.width)
            return false
        if (m.y - top < free.y || m.y + below > free.y + free.height)
            return false
    }
    return true
}

function updateOverview(root) {
    var free = freeViewportRect(root)
    var pts = overviewPoints(root)
    var key = Math.round(root.width) + "x" + Math.round(root.height) + ":" + free.x + ":" + free.width
        + ":" + free.height + ":" + root.perimeterRadius + ":" + root.bandKey + ":" + sourceSpecKey(root)
    if (key === root.overviewKey)
        return
    root.overviewKey = key
    var k = Math.max(1, _finiteNum(root.perimeterRadius, 44) / 44)
    var lo = root.specDistance * k
    var d = lo
    // A window too small to hold the hive keeps the farthest sane frame.
    var far = lo * 3
    if (free.width < 1 || free.height < 1)
        d = lo
    else if (!overviewFits(root, far, pts, free))
        d = far
    else if (!overviewFits(root, lo, pts, free)) {
        var hi = far
        for (var it = 0; it < 30; it++) {
            var mid = (lo + hi) / 2
            if (overviewFits(root, mid, pts, free))
                hi = mid
            else
                lo = mid
        }
        d = hi
    }
    root.overviewDistance = d
    if (root.coreMode || root.cameraMode === "core" || root.coreTransitioning)
        return
    if (root.cameraMode === "overview" || root.cameraMode === "fit")
        applyOverview(root)
    else if (root.cameraMode === "ease") {
        var pose = zoomPose(root, root.zoomZ)
        root.cameraDistance = pose.d
        root.cameraPitch = pose.pitch
    }
}

function easeJoin(root) {
    return Math.min(root.easeJoinDistance, root.overviewDistance)
}

// Distance and pitch z notches in from the default frame. Pitch moves
// linearly with z on the ease, so every notch turns it by the same amount.
function zoomPose(root, z) {
    var d0 = root.overviewDistance
    var j = easeJoin(root)
    if (z <= 0)
        return { d: d0, pitch: root.specPitchDeg }
    if (z < root.easeNotches) {
        var u = z / root.easeNotches
        return {
            d: d0 * Math.pow(j / d0, u),
            pitch: root.specPitchDeg + (pitchDeg(j) - root.specPitchDeg) * u
        }
    }
    var d = j / Math.pow(1.18, z - root.easeNotches)
    return { d: d, pitch: pitchDeg(d) }
}

function zoomZFor(root, d) {
    var d0 = root.overviewDistance
    var j = easeJoin(root)
    if (d <= j)
        return root.easeNotches + Math.log(j / d) / Math.log(1.18)
    if (d0 <= j)
        return 0
    var u = Math.log(d0 / d) / Math.log(d0 / j)
    return root.easeNotches * Math.max(0, Math.min(1, u))
}

function sourceSpecKey(root) {
    var specs = root.sourceLabelSpecs || []
    var key = ""
    for (var i = 0; i < specs.length; i++) {
        var sp = specs[i]
        if (sp)
            key += sp.id + ":" + _finiteNum(sp.x) + ":" + _finiteNum(sp.y) + ":" + _finiteNum(sp.z) + "|"
    }
    return key
}

function focusSelectedUnit(root) {
    var pos = unitPositionOf(root, root.selectedUnitId)
    if (!pos)
        return false
    snapOutOfCore(root)
    root.cameraMode = "follow"
    root.unitFocused = true
    setCameraTarget(root, pos.x, pos.y, pos.z)
    root.cameraDistance = 24.0
    root.cameraPitch = pitchDeg(root.cameraDistance)
    return true
}

// Fit swarm frames the whole hive like the default view (perimeter and
// every source), but stays put when a unit is selected.
function fitSwarm(root) {
    snapOutOfCore(root)
    root.cameraYaw = 0
    root.cameraMode = "fit"
    root.unitFocused = false
    applyOverview(root)
}

function freeViewportRect(root) {
    var w = Math.max(1, root.width)
    var h = Math.max(1, root.height)
    var mx = Math.round(w * 0.02)
    var my = Math.round(h * 0.02)
    var left = mx
    var top = my + root.hudHeaderH
    // Rank 3 dock: margin + 360 width + 16 gap when open.
    var right = w - (root.showInspector ? (mx + 360 + 16) : mx)
    if (right <= left)
        right = w
    var bottom = Math.max(top + 1, h - my - root.hudDispatchH)
    return Qt.rect(left, top, right - left, bottom - top)
}

function freeViewportShift(root) {
    var w = Math.max(1, root.width)
    var h = Math.max(1, root.height)
    var r = freeViewportRect(root)
    var cx = r.x + r.width / 2
    var cy = r.y + r.height / 2
    return Qt.vector2d(-(cx - w / 2) / w, (cy - h / 2) / h)
}

function lensShiftOffset(root) {
    return lensShiftFor(root, root.cameraDistance, root.cameraPitch)
}

function lensShiftFor(root, d, pitchDegValue) {
    var sh = freeViewportShift(root)
    var pitch = pitchDegValue * Math.PI / 180
    var visH = 2 * d * Math.tan(35 * Math.PI / 360)
    var aspect = (root.height > 1 && root.width > 1) ? (root.width / root.height) : (2110 / 1306)
    var visW = visH * aspect
    return Qt.vector3d(sh.x * visW, sh.y * visH * Math.cos(pitch), -sh.y * visH * Math.sin(pitch))
}

function pxAngle(root) {
    var v = root.sceneView
    return 0.6306 / Math.max(1, v ? v.height : root.height)
}

function cameraDirection(root) {
    var p = root.cameraPitch * Math.PI / 180
    return Qt.vector3d(0, -Math.sin(p), -Math.cos(p))
}

function cameraWorldPos(root) {
    var d = root.cameraDistance
    var pitch = root.cameraPitch * Math.PI / 180
    var sh = lensShiftOffset(root)
    return Qt.vector3d(
        root.cameraTargetX + sh.x,
        root.cameraTargetY + Math.sin(pitch) * d + sh.y,
        root.cameraTargetZ + Math.cos(pitch) * d + sh.z
    )
}

// Qt Quick 3D applies eulerRotation as Z, then X, then Y.
function eulerRotate(tilt, spinYDeg, local) {
    var rx = tilt.x * Math.PI / 180
    var ry = (tilt.y + spinYDeg) * Math.PI / 180
    var rz = tilt.z * Math.PI / 180
    var x = local.x, y = local.y, z = local.z
    var c = Math.cos(rz), s = Math.sin(rz)
    var x0 = x * c - y * s, y0 = x * s + y * c
    x = x0; y = y0
    c = Math.cos(rx); s = Math.sin(rx)
    var y1 = y * c - z * s, z1 = y * s + z * c
    y = y1; z = z1
    c = Math.cos(ry); s = Math.sin(ry)
    var x2 = x * c + z * s, z2 = -x * s + z * c
    return Qt.vector3d(x2, y, z2)
}

function memoryTiltEuler() { return Qt.vector3d(6.62, 0, -28.75) }
function toolsTiltEuler() { return Qt.vector3d(-0.22, 0, 13.97) }
function resultsTiltEuler() { return Qt.vector3d(-4.52, 0, 2.86) }

function ringWorld(root, tilt, spinYDeg, radius, angle) {
    var local = Qt.vector3d(radius * Math.cos(angle), 0, radius * Math.sin(angle))
    var r = eulerRotate(tilt, spinYDeg, local)
    return Qt.vector3d(root.orbCentre.x + r.x, root.orbCentre.y + r.y, root.orbCentre.z + r.z)
}

function coreFocusDistance(root) {
    var free = freeViewportRect(root)
    return Math.max(15.0, 20.0 * Math.max(1, root.height) / Math.max(1, free.width))
}

function applyCorePose(root, d) {
    setCameraTarget(root, root.orbCentre.x, root.orbCentre.y, root.orbCentre.z)
    root.cameraDistance = d
    root.cameraPitch = root.coreFocusPitch
}

function snapOutOfCore(root) {
    root.stopCoreEaseAnim()
    root.coreTransitioning = false
    root.coreEaseIntent = ""
    root.coreMode = false
    if (root.cameraMode === "core")
        root.cameraMode = "follow"
}

function finishCoreEase(root) {
    if (!root.coreTransitioning)
        return
    root.coreEaseU = 1
    applyCoreEase(root, 1)
    root.coreTransitioning = false
    root.stopCoreEaseAnim()
    if (root.coreEaseIntent === "enter") {
        root.cameraMode = "core"
        root.coreMode = true
    } else {
        root.coreMode = false
        root.cameraMode = "overview"
        applyOverview(root)
    }
    root.coreEaseIntent = ""
}

function applyCoreEase(root, u) {
    var aD = root.coreEaseFromD, bD = root.coreEaseToD
    if (aD > 0.0001 && bD > 0.0001)
        root.cameraDistance = aD * Math.pow(bD / aD, u)
    else
        root.cameraDistance = aD + (bD - aD) * u
    root.cameraPitch = root.coreEaseFromPitch + (root.coreEaseToPitch - root.coreEaseFromPitch) * u
    root.cameraTargetX = root.coreEaseFromX + (root.coreEaseToX - root.coreEaseFromX) * u
    root.cameraTargetY = root.coreEaseFromY + (root.coreEaseToY - root.coreEaseFromY) * u
    root.cameraTargetZ = root.coreEaseFromZ + (root.coreEaseToZ - root.coreEaseFromZ) * u
}

function beginCoreEase(root, intent, toD, toPitch, toX, toY, toZ, immediate) {
    root.coreEaseFromD = root.cameraDistance
    root.coreEaseFromPitch = root.cameraPitch
    root.coreEaseFromX = root.cameraTargetX
    root.coreEaseFromY = root.cameraTargetY
    root.coreEaseFromZ = root.cameraTargetZ
    root.coreEaseToD = toD
    root.coreEaseToPitch = toPitch
    root.coreEaseToX = toX
    root.coreEaseToY = toY
    root.coreEaseToZ = toZ
    root.coreEaseIntent = intent
    if (immediate || root.reducedMotion) {
        applyCoreEase(root, 1)
        root.coreTransitioning = false
        if (intent === "enter") {
            root.cameraMode = "core"
            root.coreMode = true
        } else {
            root.coreMode = false
            root.cameraMode = "overview"
            applyOverview(root)
        }
        root.coreEaseIntent = ""
        root.projectOrbLabels()
        return
    }
    root.coreTransitioning = true
    if (intent === "enter")
        root.coreMode = true
    root.coreEaseU = 0
    root.restartCoreEaseAnim()
}

function enterCoreFocus(root, immediate) {
    var d = coreFocusDistance(root)
    root.unitFocused = false
    beginCoreEase(root, "enter", d, root.coreFocusPitch, root.orbCentre.x, root.orbCentre.y, root.orbCentre.z, !!immediate)
    if (!!immediate)
        applyCorePose(root, d)
    root.projectOrbLabels()
    return true
}

function exitCoreFocus(root, immediate) {
    if (!root.coreMode && root.cameraMode !== "core" && !root.coreTransitioning)
        return false
    var s = root.overviewDistance / root.specDistance
    beginCoreEase(root, "exit", root.overviewDistance, root.specPitchDeg, 0, -6 * s, -3 * s, !!immediate)
    return true
}

function orbPickHitsCore(hit) {
    var n = hit
    while (n) {
        if (n.objectName === "hiveCore" || n.objectName === "orbBody"
                || n.objectName === "orbCore" || n.objectName === "orbNucleus"
                || n.objectName === "orbFilaments" || n.objectName === "orbShell"
                || n.objectName === "orbPulseShell" || n.objectName === "memoryTilt"
                || n.objectName === "toolsTilt" || n.objectName === "resultsTilt"
                || n.objectName === "orbRingMemory" || n.objectName === "orbRingTools"
                || n.objectName === "orbRingResults")
            return true
        n = n.parent
    }
    return false
}

function applyWheel(root, notches) {
    if (root.coreMode || root.cameraMode === "core" || (root.coreTransitioning && root.coreEaseIntent === "enter")) {
        if (root.coreTransitioning && root.coreEaseIntent === "enter")
            finishCoreEase(root)
        var step = Math.pow(1.18, -notches)
        var next = root.cameraDistance * step
        if (next > root.coreFocusMaxDistance) {
            // Wheel out past 24 m: leave core and let the overview ease take over.
            snapOutOfCore(root)
            root.zoomZ = zoomZFor(root, root.cameraDistance)
            // Fall through to the normal wheel path below.
        } else {
            root.cameraDistance = Math.max(root.coreFocusMinDistance, Math.min(root.coreFocusMaxDistance, next))
            root.cameraPitch = root.coreFocusPitch
            root.cameraMode = "core"
            root.coreMode = true
            setCameraTarget(root, root.orbCentre.x, root.orbCentre.y, root.orbCentre.z)
            root.projectOrbLabels()
            return root.cameraDistance
        }
    }
    var home = root.cameraMode === "overview" || root.cameraMode === "fit"
    var z0 = home ? 0 : root.zoomZ
    if (!home && Math.abs(zoomPose(root, z0).d - root.cameraDistance) > 1e-4)
        z0 = zoomZFor(root, root.cameraDistance)
    var n = root.easeNotches
    var zmax = n + Math.log(easeJoin(root) / (6 * 0.92)) / Math.log(1.18)
    var z1 = Math.max(0, Math.min(zmax, z0 - notches))
    var pos = unitPositionOf(root, root.selectedUnitId)
    if (z1 <= 0) {
        // Back out to the default frame; a selected unit is kept, not followed.
        root.zoomZ = 0
        root.cameraMode = pos ? "fit" : "overview"
        applyOverview(root)
        return root.cameraDistance
    }
    var pose = zoomPose(root, z1)
    var old = root.cameraDistance
    var u0 = Math.min(1, z0 / n)
    var u1 = Math.min(1, z1 / n)
    if (u0 < 1 || u1 < 1) {
        // On the ease the target slides between the default frame's look
        // point and the hive (or the selected unit) in step with the zoom.
        var s = root.overviewDistance / root.specDistance
        var hx = 0, hy = -6 * s, hz = -3 * s
        var bx = pos ? pos.x : 0, by = pos ? pos.y : 0, bz = pos ? pos.z : 0
        if (u1 > u0) {
            var fin = u0 >= 1 ? 1 : (1 - u1) / (1 - u0)
            setCameraTarget(root, bx + (root.cameraTargetX - bx) * fin, by + (root.cameraTargetY - by) * fin,
                bz + (root.cameraTargetZ - bz) * fin)
        } else if (u1 < u0) {
            var fout = u1 / u0
            setCameraTarget(root, hx + (root.cameraTargetX - hx) * fout, hy + (root.cameraTargetY - hy) * fout,
                hz + (root.cameraTargetZ - hz) * fout)
        }
        root.cameraMode = u1 < 1 ? "ease" : "follow"
    } else {
        root.cameraMode = "follow"
        if (root.wheelPivotLive && old) {
            var k = pose.d / old
            setCameraTarget(root,
                root.wheelPivotX + (root.cameraTargetX - root.wheelPivotX) * k,
                root.wheelPivotY + (root.cameraTargetY - root.wheelPivotY) * k,
                root.wheelPivotZ + (root.cameraTargetZ - root.wheelPivotZ) * k
            )
        } else {
            syncCameraTargetFromSelection(root)
        }
    }
    root.zoomZ = z1
    root.cameraDistance = pose.d
    root.cameraPitch = pose.pitch
    return root.cameraDistance
}

function _fmtDumpNum(n) {
    if (n === undefined || n === null)
        return ""
    var v = Number(n)
    if (v !== v)
        return ""
    return String(v)
}

function _tryMapFrom3DScene(root, world) {
    var v = root.sceneView
    if (!v || !v.camera || world === undefined || world === null)
        return null
    try {
        return v.mapFrom3DScene(world)
    } catch (err) {
        return null
    }
}

function _tryAppendMatrix(parts, label, node, propName) {
    if (!node || !parts)
        return
    var m = node[propName]
    if (m === undefined || m === null)
        return
    try {
        if (m.m11 === undefined)
            return
        parts.push(label + "=" + m.m11 + "," + m.m12 + "," + m.m13 + "," + m.m14 + "," + m.m21 + "," + m.m22 + "," + m.m23 + "," + m.m24 + "," + m.m31 + "," + m.m32 + "," + m.m33 + "," + m.m34 + "," + m.m41 + "," + m.m42 + "," + m.m43 + "," + m.m44)
    } catch (err) {
    }
}

function frameDump(root) {
    var rec = (root.instanceRecords && root.selectedUnitId) ? root.instanceRecords[root.selectedUnitId] : null
    var remembered = unitPositionOf(root, root.selectedUnitId)
    var sh = freeViewportShift(root)
    var aspect = (root.height > 1 && root.width > 1) ? (root.width / root.height) : Number.NaN
    var c = root.sceneCam
    var parts = []
    parts.push("frameId=" + root.placementFrameId)
    parts.push("selectedId=" + (root.selectedUnitId || ""))
    parts.push("selectedCaste=" + (rec && rec.caste ? rec.caste : ""))
    parts.push("modelKey=" + (rec && rec.modelKey ? rec.modelKey : ""))
    parts.push("instanceColor=" + (rec ? String(rec.color || "") : ""))
    parts.push("instanceScale=" + (rec ? _fmtDumpNum(rec.scale) : ""))
    parts.push("instanceX=" + (rec ? _fmtDumpNum(rec.x) : ""))
    parts.push("instanceY=" + (rec ? _fmtDumpNum(rec.y) : ""))
    parts.push("instanceZ=" + (rec ? _fmtDumpNum(rec.z) : ""))
    parts.push("instanceHeading=" + (rec ? _fmtDumpNum(rec.heading) : ""))
    parts.push("rememberedX=" + (remembered ? _fmtDumpNum(remembered.x) : ""))
    parts.push("rememberedY=" + (remembered ? _fmtDumpNum(remembered.y) : ""))
    parts.push("rememberedZ=" + (remembered ? _fmtDumpNum(remembered.z) : ""))
    parts.push("cameraMode=" + root.cameraMode)
    parts.push("cameraDistance=" + _fmtDumpNum(root.cameraDistance))
    parts.push("cameraPitch=" + _fmtDumpNum(root.cameraPitch))
    parts.push("cameraTargetX=" + _fmtDumpNum(root.cameraTargetX))
    parts.push("cameraTargetY=" + _fmtDumpNum(root.cameraTargetY))
    parts.push("cameraTargetZ=" + _fmtDumpNum(root.cameraTargetZ))
    parts.push("cameraFov=" + (c ? _fmtDumpNum(c.fieldOfView) : ""))
    parts.push("cameraAspect=" + _fmtDumpNum(aspect))
    parts.push("lensShiftX=" + _fmtDumpNum(sh.x))
    parts.push("lensShiftY=" + _fmtDumpNum(sh.y))
    if (c && c.position) {
        parts.push("cameraPosX=" + _fmtDumpNum(c.position.x))
        parts.push("cameraPosY=" + _fmtDumpNum(c.position.y))
        parts.push("cameraPosZ=" + _fmtDumpNum(c.position.z))
        parts.push("cameraEulerX=" + _fmtDumpNum(c.eulerRotation.x))
        parts.push("cameraEulerY=" + _fmtDumpNum(c.eulerRotation.y))
        parts.push("cameraEulerZ=" + _fmtDumpNum(c.eulerRotation.z))
    }
    if (c && c.scenePosition) {
        parts.push("cameraSceneX=" + _fmtDumpNum(c.scenePosition.x))
        parts.push("cameraSceneY=" + _fmtDumpNum(c.scenePosition.y))
        parts.push("cameraSceneZ=" + _fmtDumpNum(c.scenePosition.z))
    }
    _tryAppendMatrix(parts, "cameraSceneTransform", c, "sceneTransform")
    _tryAppendMatrix(parts, "cameraViewMatrix", c, "viewMatrix")
    _tryAppendMatrix(parts, "cameraProjection", c, "projection")
    _tryAppendMatrix(parts, "cameraProjectionMatrix", c, "projectionMatrix")
    if (rec) {
        var mapped = _tryMapFrom3DScene(root, Qt.vector3d(rec.x, rec.y, rec.z))
        if (mapped) {
            parts.push("projectedInstanceX=" + _fmtDumpNum(mapped.x))
            parts.push("projectedInstanceY=" + _fmtDumpNum(mapped.y))
            parts.push("projectedInstanceZ=" + _fmtDumpNum(mapped.z))
        }
    }
    var mappedT = _tryMapFrom3DScene(root, Qt.vector3d(root.cameraTargetX, root.cameraTargetY, root.cameraTargetZ))
    if (mappedT) {
        parts.push("projectedTargetX=" + _fmtDumpNum(mappedT.x))
        parts.push("projectedTargetY=" + _fmtDumpNum(mappedT.y))
        parts.push("projectedTargetZ=" + _fmtDumpNum(mappedT.z))
    }
    parts.push("viewW=" + _fmtDumpNum(root.width))
    parts.push("viewH=" + _fmtDumpNum(root.height))
    return parts.join(" ")
}

// Named readonly values for external UIA/log reads. Transparent so
// they do not add chrome or clipped pixels. Empty string if a live
// property is not a number — never a fabricated default.
function cameraEvidenceLabel(root) {
    var ev = cameraEvidence(root)
    var parts = []
    var keys = ["cameraDistance", "cameraPitch", "cameraTargetX", "cameraTargetY", "cameraTargetZ", "selectedUnitId", "framing", "cameraMode"]
    for (var i = 0; i < keys.length; i++) {
        var key = keys[i]
        if (ev[key] === undefined || ev[key] === null || ev[key] === "")
            continue
        parts.push(key + "=" + ev[key])
    }
    return parts.join(" ")
}
