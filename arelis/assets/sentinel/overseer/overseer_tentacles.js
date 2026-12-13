.pragma library

function finiteNum(v, fallback) {
    var n = Number(v)
    var fb = (fallback === undefined) ? 0 : fallback
    if (n !== n || n === Infinity || n === -Infinity)
        return fb
    return n
}

function eyeData(color, eyeMul) {
    var c = Qt.color(color)
    return Qt.vector4d(Math.pow(c.r, 2.2), Math.pow(c.g, 2.2), Math.pow(c.b, 2.2), finiteNum(eyeMul, 1.0))
}

function casteData(root, caste, eyeMul) {
    var c = Qt.color(root.casteColors[caste] || root.casteColors.warden)
    return Qt.vector4d(Math.pow(c.r, 2.2), Math.pow(c.g, 2.2), Math.pow(c.b, 2.2), finiteNum(eyeMul, 1.0))
}

function fillTentacleEntries(root, recs) {
    root.ensureLists()
    var buckets = { "0": [], "1": [], "2": [] }
    var recKeys = recs ? Object.keys(recs) : []
    for (var i = 0; i < recKeys.length; i++) {
        var rec = recs[recKeys[i]]
        if (!rec || String(rec.modelKey).indexOf(":head") < 0)
            continue
        var lod = 2
        if (String(rec.modelKey).indexOf(":0:") >= 0)
            lod = 0
        else if (String(rec.modelKey).indexOf(":1:") >= 0)
            lod = 1
        var idx = Math.floor(finiteNum(rec.index, -1) + 0.5)
        if (idx < 0)
            continue
        var extra = root.tentacleUnitState[rec.unit_id] || ({})
        var dim = finiteNum(extra.eyeMul, finiteNum(rec.dim, 1.0))
        if (extra.wLimp > 0.5)
            dim = 0.35
        var n = root.strandsByLod[lod]
        for (var slot = 0; slot < n; slot++) {
            var e = root.acquireEntry()
            e.position = Qt.vector3d(0, 0, 0)
            e.eulerRotation = Qt.vector3d(0, 0, 0)
            e.scale = Qt.vector3d(1, 1, 1)
            // White instance colour (fix #1); dim rides in INSTANCE_DATA.w, caste in unitTex T7.yzw.
            e.color = "#ffffff"
            e.customData = Qt.vector4d(idx, slot, lod, dim)
            buckets[String(lod)].push(e)
        }
    }
    var counts = ({})
    var kinds = ["0", "1", "2"]
    for (var ci = 0; ci < kinds.length; ci++) {
        var key = kinds[ci]
        root.releaseList("__tentacle_" + key, root.tentacleLists[key])
        root.tentacleLists[key].instances = buckets[key]
        root.liveByKey["__tentacle_" + key] = buckets[key]
        counts[key] = buckets[key].length
    }
    root.tentacleCounts = counts
}

function qFromYaw(deg) {
    var a = finiteNum(deg, 0) * Math.PI / 360.0
    return Qt.vector4d(0, Math.sin(a), 0, Math.cos(a))
}

function qrot(q, v) {
    var cx = q.y * v.z - q.z * v.y
    var cy = q.z * v.x - q.x * v.z
    var cz = q.x * v.y - q.y * v.x
    var dx = cx + q.w * v.x, dy = cy + q.w * v.y, dz = cz + q.w * v.z
    return Qt.vector3d(
        v.x + 2.0 * (q.y * dz - q.z * dy),
        v.y + 2.0 * (q.z * dx - q.x * dz),
        v.z + 2.0 * (q.x * dy - q.y * dx)
    )
}

function qinv(q) {
    return Qt.vector4d(-q.x, -q.y, -q.z, q.w)
}

function worldToLocal(world, pos, q, scale) {
    var d = Qt.vector3d(world.x - pos.x, world.y - pos.y, world.z - pos.z)
    var loc = qrot(qinv(q), d)
    var s = Math.max(scale, 1e-4)
    return Qt.vector3d(loc.x / s, loc.y / s, loc.z / s)
}

function inOutCubic(t) {
    t = Math.max(0, Math.min(1, t))
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2
}

function easeToward(cur, target, dt, duration) {
    if (duration <= 1e-4)
        return target
    var k = Math.min(1, dt / duration)
    k = inOutCubic(k)
    return cur + (target - cur) * k
}

function stepTentacleWeights(root, dt) {
    var st = root.tentacleUnitState || ({})
    var keys = Object.keys(st)
    for (var i = 0; i < keys.length; i++) {
        var s = st[keys[i]]
        if (!s)
            continue
        var state = String(s.state || "").toUpperCase()
        var speed = finiteNum(s.speed, 0.55)
        var fetching = s.open_fetches > 0 || state.indexOf("ENGAGED_HARVEST") >= 0
        var defense = state.indexOf("ENGAGED_DEFENSE") >= 0
        var sanitize = state.indexOf("ENGAGED_SANITIZE") >= 0
        var emp = s.limp || state.indexOf("EMP") >= 0 || state.indexOf("HALT") >= 0
        var docked = state.indexOf("DOCKED") >= 0
        var returning = state.indexOf("RETURNING") >= 0
        var mode = "cruise"
        var tIdle = 0, tReach = 0, tHold = 0, tCoil = 0, tLimp = 0
        if (emp)
            mode = "limp", tLimp = 1
        else if (defense)
            mode = "strike"
        else if (sanitize)
            mode = "sanitize", tHold = 1
        else if (s.grabClock >= 0)
            mode = "grab"
        else if (fetching && s.target)
            mode = "reach", tReach = 1
        else if (returning || s.wCoil > 0.2)
            mode = "carry", tCoil = 1
        else if (docked || speed < 0.2)
            mode = "idle", tIdle = 1
        else if (fetching && !s.target)
            mode = "idle", tIdle = 0.6
        if (mode !== s.mode) {
            s.time0 = root.sceneTime
            s.mode = mode
            if (mode === "grab")
                s.grabClock = 0
            if (mode === "strike")
                s.strikeClock = 0
        }
        // Detect a fetch closing: start the grab / coil choreography.
        if (!emp && s.prevFetches > 0 && s.open_fetches <= 0 && s.grabClock < 0 && (s.wReach > 0.2 || fetching || returning)) {
            s.grabClock = 0
            s.mode = "grab"
            s.time0 = root.sceneTime
        }
        s.prevFetches = s.open_fetches
        if (s.grabClock >= 0) {
            s.grabClock += dt
            var g = s.grabClock
            // SPEC: close claws 0.25 s, hold 0.6 s, coil from +0.3 s over 0.7 s.
            // Release hook arms once coil reaches 0.3 (section 6 contact fix).
            s.clawOpenArm = (g < 0.25) ? (0.75 - 0.70 * Math.min(1, g / 0.25)) : 0.05
            tHold = (g < 0.25) ? 0 : ((g < 0.85) ? inOutCubic((g - 0.25) / 0.6) : 1)
            tCoil = (g < 0.3) ? 0 : inOutCubic(Math.min(1, (g - 0.3) / 0.7))
            if (tCoil > 0.3)
                tHold = Math.min(tHold, Math.max(0, 1 - (tCoil - 0.3) / 0.4))
            if (g > 2.0 && returning)
                tHold = 0, tCoil = 1
            if (g > 4.5)
                s.grabClock = -1, tCoil = 0, tHold = 0
        }
        if (mode === "strike") {
            s.strikeClock = finiteNum(s.strikeClock, 0) + dt
            var cyc = s.strikeClock % 1.4
            if (cyc < 0.35)
                s.wStrike = -inOutCubic(cyc / 0.35)
            else if (cyc < 0.53)
                s.wStrike = Math.min(1, 1 - Math.pow(2, -10 * (cyc - 0.35) / 0.18))
            else if (cyc < 0.78)
                s.wStrike = 1
            else
                s.wStrike = 1 - inOutCubic((cyc - 0.78) / 0.62)
            s.clawOpen = 0.85
        } else {
            s.wStrike = easeToward(finiteNum(s.wStrike, 0), 0, dt, 0.4)
            s.clawOpen = easeToward(finiteNum(s.clawOpen, 0.10), 0.10, dt, 0.3)
        }
        s.wIdle = easeToward(finiteNum(s.wIdle, 0), tIdle, dt, 0.8)
        s.wReach = easeToward(finiteNum(s.wReach, 0), tReach, dt, 0.9)
        s.wHold = easeToward(finiteNum(s.wHold, 0), tHold, dt, 0.4)
        s.wCoil = easeToward(finiteNum(s.wCoil, 0), tCoil, dt, 0.5)
        s.wLimp = easeToward(finiteNum(s.wLimp, 0), tLimp, dt, tLimp > 0.5 ? 1.2 : 0.8)
        if (mode === "reach")
            s.clawOpenArm = easeToward(finiteNum(s.clawOpenArm, 0.10), 0.75, dt, 0.4)
        else if (s.grabClock < 0)
            s.clawOpenArm = easeToward(finiteNum(s.clawOpenArm, 0.10), 0.10, dt, 0.4)
        st[keys[i]] = s
    }
    root.tentacleUnitState = st
}

// Per-frame unit poses for the unit texture (Pass E).
function unitTexRows(root) {
    var out = []
    var recs = root.instanceRecords || ({})
    var keys = Object.keys(recs)
    for (var i = 0; i < keys.length; i++) {
        var rec = recs[keys[i]]
        if (!rec || String(rec.modelKey).indexOf(":head") < 0)
            continue
        var pos = root.unitPositionOf(rec.unit_id) || { x: rec.x, y: rec.y, z: rec.z }
        var yaw = rec.heading
        var os = root.orbitEntries ? root.orbitEntries[rec.unit_id] : null
        if (os && os.entries.length)
            yaw = os.entries[0].eulerRotation.y
        var extra = root.tentacleUnitState[rec.unit_id] || ({})
        var q = qFromYaw(yaw)
        var targetL = Qt.vector3d(2.45, 0, 0)
        if (extra.target && extra.target.length >= 3)
            targetL = worldToLocal(
                Qt.vector3d(extra.target[0], extra.target[1], extra.target[2]),
                Qt.vector3d(pos.x, pos.y, pos.z), q, rec.scale
            )
        var holdL = Qt.vector3d(1.05, -0.72, 0)
        var wCoil = finiteNum(extra.wCoil, 0)
        // Raise wPart so the bundle parts earlier (SPEC section 6, wCoil 0.2 contact).
        var wPart = Math.min(1.0, 8.0 * wCoil * (1.0 - wCoil) + 0.35 * Math.min(1, wCoil / 0.2))
        out.push({
            index: Math.floor(finiteNum(rec.index, extra.index) + 0.5),
            x: pos.x, y: pos.y, z: pos.z,
            scale: rec.scale,
            qx: q.x, qy: q.y, qz: q.z, qw: q.w,
            speed: finiteNum(extra.speed, 0.55),
            kappa: finiteNum(extra.kappa, 0),
            phase: finiteNum(extra.phase, 0),
            lenMul: finiteNum(extra.lenMul, 1.0),
            wIdle: Math.min(finiteNum(extra.wIdle, 0), (String(rec.modelKey).indexOf(":2:") >= 0) ? 0.15 : 0.30),
            wReach: finiteNum(extra.wReach, 0),
            wHold: finiteNum(extra.wHold, 0),
            wCoil: wCoil,
            wStrike: finiteNum(extra.wStrike, 0),
            wLimp: finiteNum(extra.wLimp, 0),
            clawOpen: finiteNum(extra.clawOpen, 0.10),
            clawOpenArm: finiteNum(extra.clawOpenArm, 0.10),
            txx: targetL.x, txy: targetL.y, txz: targetL.z, wPart: wPart,
            hx: holdL.x, hy: holdL.y, hz: holdL.z,
            time0: finiteNum(extra.time0, 0),
            kHold: finiteNum(extra.kHold, 0.4),
            casteLin: eyeData(rec.color || root.casteColors[rec.caste], 1.0)
        })
    }
    return out
}

function refreshUnitTex(root) {
    if (!root.unitTexData)
        return
    var rows = unitTexRows(root)
    var flat = []
    // Pre-size 128 * 32 with zeros, then write each unit into its index row.
    for (var z = 0; z < 128 * 32; z++)
        flat.push(0)
    for (var i = 0; i < rows.length; i++) {
        var r = rows[i]
        var idx = r.index
        if (idx < 0 || idx >= 128)
            continue
        var o = idx * 32
        flat[o+0] = r.x; flat[o+1] = r.y; flat[o+2] = r.z; flat[o+3] = r.scale
        flat[o+4] = r.qx; flat[o+5] = r.qy; flat[o+6] = r.qz; flat[o+7] = r.qw
        flat[o+8] = r.speed; flat[o+9] = r.kappa; flat[o+10] = r.phase; flat[o+11] = r.lenMul
        flat[o+12] = r.wIdle; flat[o+13] = r.wReach; flat[o+14] = r.wHold; flat[o+15] = r.wCoil
        flat[o+16] = r.wStrike; flat[o+17] = r.wLimp; flat[o+18] = r.clawOpen; flat[o+19] = r.clawOpenArm
        flat[o+20] = r.txx; flat[o+21] = r.txy; flat[o+22] = r.txz; flat[o+23] = r.wPart
        flat[o+24] = r.hx; flat[o+25] = r.hy; flat[o+26] = r.hz; flat[o+27] = r.time0
        flat[o+28] = r.kHold; flat[o+29] = r.casteLin.x; flat[o+30] = r.casteLin.y; flat[o+31] = r.casteLin.z
    }
    root.unitTexData.refreshFlat(flat)
}
