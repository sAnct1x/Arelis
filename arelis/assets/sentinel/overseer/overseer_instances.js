.pragma library

function finiteNum(v, fallback) {
    var n = Number(v)
    var fb = (fallback === undefined) ? 0 : fallback
    if (n !== n || n === Infinity || n === -Infinity)
        return fb
    return n
}

function finiteCoord(v, fallback) {
    var n = finiteNum(v, fallback)
    var fb = (fallback === undefined) ? 0 : fallback
    if (Math.abs(n) > 48)
        return fb
    return n
}

function applyFrame(root, frame) {
    if (!frame || !frame.buckets)
        return
    root.placementFrameId += 1
    var recs = ({})
    root.reachNext = ({})
    var tstate = ({})
    ensureLists(root)
    releaseAllLists(root)
    var buckets = frame.buckets
    var counts = ({})
    var used = 0
    var tris = 0
    var lods = [0, 0, 0]
    var live = 0
    var animSpecs = []
    var orbitSpecs = []
    var orbitBy = ({})
    for (var ci = 0; ci < root.casteIds.length; ci++) {
        var caste = root.casteIds[ci]
        for (var lod = 0; lod < 3; lod++) {
            var rows = buckets[caste + ":" + lod] || []
            lods[lod] += rows.length
            var partsThisLod = ["head"]
            for (var pi = 0; pi < partsThisLod.length; pi++) {
                var part = partsThisLod[pi]
                var key = caste + ":" + lod + ":" + part
                var lst = root.lists[key]
                if (!lst)
                    continue
                var entries = []
                for (var i = 0; i < rows.length; i++) {
                    var row = rows[i]
                    var uEntry = fillUnitEntry(root, row, caste, key, recs)
                    entries.push(uEntry)
                    if (row && row.unit_id && !tstate[row.unit_id]) {
                        var prev = root.tentacleUnitState[row.unit_id] || ({})
                        tstate[row.unit_id] = {
                            speed: (row.speed === undefined || row.speed === null) ? 0.55 : row.speed,
                            limp: row.limp ? 1 : 0,
                            reach: finiteNum(row.reach, 0),
                            phase: finiteNum(row.phase, 0),
                            target: row.target || null,
                            lenMul: finiteNum(row.lenMul, 1.0),
                            kappa: finiteNum(row.kappa, 0),
                            state: String(row.state || ""),
                            open_fetches: finiteNum(row.open_fetches, 0),
                            eyeMul: finiteNum(row.eyeMul, 1.0),
                            index: finiteNum(row.index, 0),
                            caste: caste,
                            color: row.color || root.casteColors[caste],
                            eye: row.eye || root.casteColors[caste],
                            wIdle: finiteNum(prev.wIdle, 0),
                            wReach: finiteNum(prev.wReach, 0),
                            wHold: finiteNum(prev.wHold, 0),
                            wCoil: finiteNum(prev.wCoil, 0),
                            wStrike: finiteNum(prev.wStrike, 0),
                            wLimp: finiteNum(prev.wLimp, 0),
                            clawOpen: finiteNum(prev.clawOpen, 0.10),
                            clawOpenArm: finiteNum(prev.clawOpenArm, 0.10),
                            time0: (prev.time0 === undefined) ? root.sceneTime : prev.time0,
                            mode: prev.mode || "cruise",
                            kHold: finiteNum(prev.kHold, 0.4),
                            grabClock: finiteNum(prev.grabClock, -1),
                            strikeClock: finiteNum(prev.strikeClock, -1)
                        }
                    }
                    var orb = row ? row.orbit : null
                    if (orb && orb.length >= 7) {
                        var os = orbitBy[row.unit_id]
                        if (!os) {
                            os = {
                                o: orb, t0: root.sceneTime, entries: [],
                                cx: Math.cos(orb[0]), sx: Math.sin(orb[0]),
                                cy: Math.cos(orb[1]), sy: Math.sin(orb[1])
                            }
                            orbitBy[row.unit_id] = os
                            orbitSpecs.push(os)
                        }
                        os.entries.push(uEntry)
                        continue
                    }
                    var rvx = finiteNum(row ? row.vx : 0, 0)
                    var rvy = finiteNum(row ? row.vy : 0, 0)
                    var rvz = finiteNum(row ? row.vz : 0, 0)
                    if (rvx !== 0 || rvy !== 0 || rvz !== 0) {
                        animSpecs.push({
                            entry: uEntry,
                            vx: rvx,
                            vy: rvy,
                            vz: rvz
                        })
                    }
                }
                lst.instances = entries
                root.liveByKey[key] = entries
                counts[key] = entries.length
                live += entries.length
                if (entries.length > 0) {
                    used += 1
                    tris += (root.meshTris[String(lod)] || 0) * entries.length
                }
            }
        }
    }
    root.unitAnimSpecs = animSpecs
    root.unitOrbitSpecs = orbitSpecs
    root.orbitEntries = orbitBy
    root.reachState = root.reachNext
    root.tentacleUnitState = tstate
    counts["__particles"] = 0
    var cEntries = fillConduitEntries(root, frame.conduits || [])
    counts["__conduits"] = cEntries.length
    live += cEntries.length
    applyGlyphTrails(root, frame.glyphTrails || [])
    applyBands(root, frame.bands || [], frame.perimeter)
    root.fieldEdgePoints = frame.fieldEdge || []
    if (frame.barrier)
        root.barrierSpec = frame.barrier
    root.egressMuted = !!frame.egressMuted
    root.gateList = frame.gates || []
    root.harvestLinks = frame.links || []
    root.fillGateInstances()
    root.rebuildLinkMesh()
    root.hiveActivity = Math.max(0, Math.min(1, finiteNum(frame.hiveActivity, 0)))
    root.applyOrb(frame.orb || ({}))
    root.sourceNodeSpecs = frame.sourceNodes || []
    root.fillSourceEntries(root.sourceNodeSpecs)
    root.fillBeadEntries()
    root.rebuildOrbOrnaments()
    counts["__glyphs"] = root.glyphCount
    live += root.glyphCount
    root.fillTentacleEntries(recs)
    root.liveCounts = counts
    root.budgetTris = tris
    root.unitDrawCalls = mergeUnitDraws(root)
    root.budgetDrawCalls = root.unitDrawCalls + 23  // SCENE_FIXED_DRAW: + harvest link glow pass
    root.lodCounts = lods
    recountEntries(root, live)
    root.instanceRecords = recs
    rememberUnitPositions(root, buckets)
    root.fillEyeGlints()
    root.sourceLabelSpecs = frame.sourceLabels || []
    root.updateOverview()
    root.projectSourceLabels()
    root.refreshUnitTex()
    var b = frame.budget
    if (b) {
        if (b.unitTris !== undefined && b.unitTris !== tris)
            root.budgetFileTris = b.unitTris
    }
}

function applyUnits(root, units) {
    // Fallback when the host sends a raw unit list (tests / snapshot).
    applyFrame(root, { buckets: _bucketize(root, units || []) })
}

function applyHud(root, hud) {
    if (!hud)
        return
    if (hud.pills !== undefined)
        root.hudPills = hud.pills
    if (hud.swarmRows !== undefined)
        root.swarmRows = hud.swarmRows
    if (hud.inspector !== undefined)
        root.inspectorCard = hud.inspector
    if (hud.logs !== undefined)
        root.hudLogs = hud.logs
    if (hud.ticks !== undefined)
        root.replayTicks = hud.ticks
    if (hud.statusLine)
        root.hudStatusLine = hud.statusLine
    if (hud.commandStatus !== undefined)
        root.hudCommandStatus = hud.commandStatus
}

function rememberUnitPositions(root, buckets) {
    var next = ({})
    if (!buckets)
        return
    var keys = Object.keys(buckets)
    for (var i = 0; i < keys.length; i++) {
        var rows = buckets[keys[i]] || []
        for (var r = 0; r < rows.length; r++) {
            var row = rows[r]
            if (row && row.unit_id) {
                var pos = root.readRowPos(row)
                if (pos)
                    next[row.unit_id] = pos
            }
        }
    }
    root.unitPositions = next
    root.syncCameraTargetFromSelection()
}

function _bucketize(root, units) {
    var buckets = {}
    var ci, lod
    for (ci = 0; ci < root.casteIds.length; ci++) {
        for (lod = 0; lod < 3; lod++)
            buckets[root.casteIds[ci] + ":" + lod] = []
    }
    for (var i = 0; i < units.length; i++) {
        var u = units[i]
        var caste = (u.caste || "warden").toLowerCase()
        if (root.casteIds.indexOf(caste) < 0)
            caste = "warden"
        lod = u.lod === undefined ? 1 : Math.max(0, Math.min(2, u.lod))
        var pos = u.position || [u.x || 0, u.y || 0, u.z || 0]
        var vel = u.velocity || [u.vx || 0, u.vy || 0, u.vz || 0]
        buckets[caste + ":" + lod].push({
            unit_id: u.unit_id || "",
            x: pos[0], y: pos[1], z: pos.length > 2 ? pos[2] : 0,
            vx: vel[0] || 0, vy: vel[1] || 0, vz: vel.length > 2 ? (vel[2] || 0) : 0,
            heading_deg: u.heading_deg || 0,
            scale: u.scale === undefined ? 0.36 : u.scale,
            color: root.casteColors[caste],
            phase: u.phase || i * 1.7,
            claw: u.claw || 0.45,
            limp: u.limp || 0,
            speed: (u.speed === undefined || u.speed === null) ? 1.0 : u.speed
        })
    }
    return buckets
}

function releaseEntry(root, entry) {
    if (!entry)
        return
    entry.scale = Qt.vector3d(0, 0, 0)
    var pool = root.entryPool || []
    pool.push(entry)
    root.entryPool = pool
}

function releaseList(root, key, lst) {
    var old = (root.liveByKey && root.liveByKey[key]) ? root.liveByKey[key] : []
    if (root.liveByKey)
        root.liveByKey[key] = []
    if (lst)
        lst.instances = []
    for (var i = 0; i < old.length; i++)
        releaseEntry(root, old[i])
}

function releaseAllLists(root) {
    ensureLists(root)
    var keys = Object.keys(root.lists)
    for (var i = 0; i < keys.length; i++)
        releaseList(root, keys[i], root.lists[keys[i]])
    releaseList(root, "__particles", root.particleList)
    releaseList(root, "__conduits", root.conduitList)
    releaseList(root, "__sources", root.sourceList)
    releaseList(root, "__memBeads", root.memoryBeadList)
    releaseList(root, "__toolBeads", root.toolBeadList)
    releaseList(root, "__tentacle_0", root.tentacleLists["0"])
    releaseList(root, "__tentacle_1", root.tentacleLists["1"])
    releaseList(root, "__tentacle_2", root.tentacleLists["2"])
    root.conduitSpecs = []
    root.unitAnimSpecs = []
    root.unitOrbitSpecs = []
    root.orbitEntries = ({})
}

function fillUnitEntry(root, row, caste, key, recs) {
    var e = root.acquireEntry()
    e.position = Qt.vector3d(finiteCoord(row.x), finiteCoord(row.y), finiteCoord(row.z))
    e.eulerRotation = Qt.vector3d(0, -finiteNum(row.heading_deg), 0)
    var sc = finiteNum(row.scale, 1.0)
    if (sc < 0.20)
        sc = 0.20
    if (sc > 3.0)
        sc = 3.0
    e.scale = Qt.vector3d(sc, sc, sc)
    // Qt multiplies COLOR by the instance colour and BASE_COLOR by COLOR: keep it white (fix-c05bb78 #1).
    e.color = "#ffffff"
    var uid = row && row.unit_id ? row.unit_id : ""
    reachSlot(root, uid, row.reach)
    var dim = finiteNum(row.dim, 1.0)
    if (dim <= 0)
        dim = 1.0
    // INSTANCE_DATA = (eye colour rgb linear, eyeMul); rim and seam use the eye colour too.
    e.customData = root.eyeData(row.eye || row.color || root.casteColors[caste], finiteNum(row.eyeMul, 1.0))
    if (uid && recs) {
        if (!recs[uid] || String(key).indexOf(":head") >= 0) {
            recs[uid] = {
                unit_id: uid,
                caste: caste,
                modelKey: key || "",
                index: finiteNum(row.index, 0),
                x: e.position.x,
                y: e.position.y,
                z: e.position.z,
                scale: sc,
                color: row.color || root.casteColors[caste],
                eye: row.eye || root.casteColors[caste],
                heading: -finiteNum(row.heading_deg),
                dim: dim
            }
        }
    }
    return e
}

function applyGlyphTrails(root, trails) {
    var list = trails || []
    var key = ""
    var births = ({})
    for (var i = 0; i < list.length; i++) {
        var tr = list[i]
        key += String(tr.id) + "|"
        var had = root.glyphTrailBirth[tr.id]
        births[tr.id] = (had !== undefined) ? had : root.sceneTime - finiteNum(tr.age_s, 0)
    }
    root.glyphTrailBirth = births
    if (key === root.glyphTrailKey && root.glyphList !== null)
        return
    root.glyphTrailKey = key
    if (root.glyphList === null)
        root.glyphList = root.createInstanceList()
    releaseList(root, "__glyphs", root.glyphList)
    var entries = []
    for (var ti = 0; ti < list.length; ti++) {
        var t = list[ti]
        var lanes = t.lanes || []
        for (var li = 0; li < lanes.length && li < 2; li++) {
            var text = String(lanes[li] || "")
            for (var ci = 0; ci < text.length && ci < 60; ci++) {
                var code = text.charCodeAt(ci)
                if (code < 33 || code > 126)
                    continue
                var e = root.acquireEntry()
                e.position = Qt.vector3d(finiteCoord(t.x), finiteNum(t.y), finiteCoord(t.z))
                e.eulerRotation = Qt.vector3d(0, 0, 0)
                e.scale = Qt.vector3d(1, 1, 1)
                e.color = t.color
                e.customData = Qt.vector4d(ci, births[t.id], code - 32, li + 2 * Math.min(text.length, 60))
                entries.push(e)
            }
        }
    }
    root.glyphList.instances = entries
    root.liveByKey["__glyphs"] = entries
    root.glyphCount = entries.length
}

function bandPoint(band, lane, theta) {
    // Spec space is +Z up: Rx(tilt_x) * Ry(tilt_y), lift by height, draw at (x, z, -y).
    var x = Math.cos(theta) * lane.r
    var y = Math.sin(theta) * lane.r
    var z = lane.z
    var cy = Math.cos(band.tilt_y), sy = Math.sin(band.tilt_y)
    var x1 = x * cy + z * sy
    var z1 = -x * sy + z * cy
    var cx = Math.cos(band.tilt_x), sx = Math.sin(band.tilt_x)
    var y2 = y * cx - z1 * sx
    var z2 = y * sx + z1 * cx
    return Qt.vector3d(x1, z2 + band.height, -y2)
}

function applyBands(root, bands, perimeter) {
    var list = bands || []
    var key = String(finiteNum(perimeter, 39)) + "|core:" + root.laneCoreMul
    for (var i = 0; i < list.length; i++) {
        var lanes = list[i].lanes || []
        for (var li = 0; li < lanes.length; li++)
            key += "|" + list[i].caste + ":" + lanes[li].r
    }
    root.bandSpecs = list
    root.perimeterRadius = finiteNum(perimeter, 44)
    root.updateResultsOrbit()
    if (key === root.bandKey)
        return
    root.bandKey = key
    // All lane guides in one line mesh with per-vertex caste colour:
    // edge lanes brighter than middle lanes.
    var pos = []
    var col = []
    var segs = 128
    for (var bi = 0; bi < list.length; bi++) {
        var band = list[bi]
        var c = Qt.color(root.casteColors[band.caste] || root.casteColors.warden)
        var bl = band.lanes || []
        for (var lj = 0; lj < bl.length; lj++) {
            var edge = (lj === 0 || lj === bl.length - 1)
            var k = (edge ? root.laneEdgeEmission : root.laneMidEmission) * root.laneCoreMul
            // Vertex colours reach the shader as linear light, so convert
            // the sRGB target (caste colour times k) or the guides render
            // at about twice the intended brightness.
            var cv = Qt.vector4d(Math.pow(c.r * k, 2.2), Math.pow(c.g * k, 2.2),
                                 Math.pow(c.b * k, 2.2), 1.0)
            var prev = bandPoint(band, bl[lj], 0)
            for (var sI = 1; sI <= segs; sI++) {
                var next = bandPoint(band, bl[lj], sI * 2 * Math.PI / segs)
                pos.push(prev, next)
                col.push(cv, cv)
                prev = next
            }
        }
    }
    root.bandGuideColors = col
    root.bandGuidePositions = pos
}

function reachSlot(root, uid, reach) {
    var n = Math.max(0, Math.min(3, Math.floor(finiteNum(reach, 0))))
    if (!uid)
        return { n: n, prev: n, t: -10 }
    var done = root.reachNext[uid]
    if (done)
        return done
    var old = root.reachState[uid]
    var st
    if (!old)
        st = { n: n, prev: 0, t: n > 0 ? root.sceneTime : -10 }
    else if (old.n !== n)
        st = { n: n, prev: old.n, t: root.sceneTime }
    else
        st = old
    root.reachNext[uid] = st
    return st
}

function recountEntries(root, live) {
    root.liveEntryCount = live
    root.pooledEntryCount = root.entryPool ? root.entryPool.length : 0
    root.totalEntryCount = root.liveEntryCount + root.pooledEntryCount
}

function ensureLists(root) {
    if (root.particleList === null)
        root.particleList = root.createInstanceList()
    if (root.conduitList === null)
        root.conduitList = root.createInstanceList()
    if (root.descriptors.length)
        return
    var desc = []
    var next = ({})
    for (var ci = 0; ci < root.casteIds.length; ci++) {
        for (var lod = 0; lod < 3; lod++) {
            var key = root.casteIds[ci] + ":" + lod + ":head"
            next[key] = root.createInstanceList()
            desc.push({
                key: key,
                caste: root.casteIds[ci],
                lod: lod,
                part: "head",
                source: "meshes/sentinel_head_lod" + lod + "_mesh.mesh"
            })
        }
    }
    root.lists = next
    root.descriptors = desc
    var mdesc = []
    var mlists = ({
        "0": root.mergedHead0,
        "1": root.mergedHead1,
        "2": root.mergedHead2
    })
    for (var mlod = 0; mlod < 3; mlod++) {
        mdesc.push({
            key: String(mlod),
            lod: mlod,
            part: "head",
            source: "meshes/sentinel_head_lod" + mlod + "_mesh.mesh"
        })
    }
    root.mergedLists = mlists
    root.mergedDescriptors = mdesc
}

function mergeUnitDraws(root) {
    // One instanced draw per lod, across every caste. Eyes and seams
    // live in the head mesh; only the instance colour changes.
    var mc = ({})
    var used = 0
    var mkeys = Object.keys(root.mergedLists)
    for (var i = 0; i < mkeys.length; i++) {
        var mkey = mkeys[i]
        var entries = []
        for (var ci = 0; ci < root.casteIds.length; ci++) {
            var ck = root.casteIds[ci] + ":" + mkey + ":head"
            var insts = (root.lists[ck] && root.lists[ck].instances) ? root.lists[ck].instances : []
            for (var j = 0; j < insts.length; j++)
                entries.push(insts[j])
        }
        root.mergedLists[mkey].instances = entries
        mc[mkey] = entries.length
        if (entries.length > 0)
            used += 1
    }
    root.mergedCounts = mc
    return used
}

function setParticles(root, rows) {
    ensureLists(root)
    if (!root.particleList)
        return
    releaseList(root, "__particles", root.particleList)
    var entries = []
    for (var i = 0; i < rows.length; i++) {
        var row = rows[i]
        var vis = row.visible
        if (vis === undefined || vis === null)
            vis = 1
        if (vis <= 0)
            continue
        var e = root.acquireEntry()
        e.position = Qt.vector3d(finiteCoord(row.x), finiteCoord(row.y), finiteCoord(row.z))
        var sc = vis
        if (sc > 1)
            sc = 1
        e.scale = Qt.vector3d(sc, sc, sc)
        e.color = "#d9ccff"
        entries.push(e)
    }
    root.particleList.instances = entries
    root.liveByKey["__particles"] = entries
    var nextCounts = ({})
    var src = root.liveCounts || ({})
    var ckeys = Object.keys(src)
    for (var ci = 0; ci < ckeys.length; ci++)
        nextCounts[ckeys[ci]] = src[ckeys[ci]]
    nextCounts["__particles"] = entries.length
    root.liveCounts = nextCounts
    recountEntries(root, liveEntryCountFromLists(root))
}

function evalConduitSpec(spec, tSec) {
    var kind = spec.kind || "packet"
    var phase = finiteNum(spec.phase, 0)
    var baseSc = finiteNum(spec.scale, 0.75)
    var sx = finiteCoord(spec.sx, 0)
    var sy = finiteCoord(spec.sy, 0)
    var sz = finiteCoord(spec.sz, 0)
    if (kind === "node") {
        var nsc = baseSc * (0.88 + 0.22 * Math.sin(tSec * 3.2 + phase * 6.2831853))
        return { x: sx, y: sy, z: sz, scale: Math.max(0.15, Math.min(2.5, nsc)) }
    }
    var speed = finiteNum(spec.speed, 0.75)
    var t = (phase + tSec * speed) % 1.0
    if (t < 0)
        t += 1.0
    var u = 1.0 - t
    var cx = finiteCoord(spec.cx, sx * 0.5)
    var cy = finiteCoord(spec.cy, Math.max(sy, 0.5) + 1.4)
    var cz = finiteCoord(spec.cz, sz * 0.5)
    var ex = finiteCoord(spec.ex, 0)
    var ey = finiteCoord(spec.ey, 0)
    var ez = finiteCoord(spec.ez, 0)
    var px = u * u * sx + 2.0 * u * t * cx + t * t * ex
    var py = u * u * sy + 2.0 * u * t * cy + t * t * ey
    var pz = u * u * sz + 2.0 * u * t * cz + t * t * ez
    var pulse = 0.65 + 0.55 * Math.sin(t * Math.PI)
    var psc = Math.max(0.15, Math.min(2.2, baseSc * pulse))
    return { x: px, y: py, z: pz, scale: psc }
}

function fillConduitEntries(root, specs) {
    ensureLists(root)
    if (!root.conduitList || !specs || !specs.length) {
        root.conduitSpecs = []
        if (root.conduitList)
            root.conduitList.instances = []
        root.liveByKey["__conduits"] = []
        return []
    }
    var entries = []
    var cleanSpecs = []
    var tSec = finiteNum(root.sceneTime, 0)
    for (var i = 0; i < specs.length; i++) {
        var sp = specs[i]
        if (!sp)
            continue
        var e = root.acquireEntry()
        var st = evalConduitSpec(sp, tSec)
        var psc = st.scale * 0.0022
        e.position = Qt.vector3d(st.x, st.y, st.z)
        e.scale = Qt.vector3d(psc, psc, psc)
        e.color = sp.color || "#38bdf8"
        entries.push(e)
        cleanSpecs.push(sp)
    }
    root.conduitSpecs = cleanSpecs
    root.conduitList.instances = entries
    root.liveByKey["__conduits"] = entries
    return entries
}

function stepConduits(root) {
    var specs = root.conduitSpecs
    if (!specs || !specs.length || !root.liveByKey)
        return
    var entries = root.liveByKey["__conduits"] || []
    if (entries.length !== specs.length)
        return
    var tSec = finiteNum(root.sceneTime, 0)
    for (var i = 0; i < specs.length; i++) {
        var st = evalConduitSpec(specs[i], tSec)
        var psc = st.scale * 0.0022
        var e = entries[i]
        e.position = Qt.vector3d(st.x, st.y, st.z)
        e.scale = Qt.vector3d(psc, psc, psc)
    }
}

function stepOrbits(root) {
    // band_point() of the runtime at theta + omega * (time since the frame).
    var orbits = root.unitOrbitSpecs
    if (!orbits || !orbits.length)
        return
    var t = root.sceneTime
    for (var i = 0; i < orbits.length; i++) {
        var os = orbits[i]
        var o = os.o
        var th = o[6] + o[5] * (t - os.t0)
        var c = Math.cos(th), s = Math.sin(th)
        var x = c * o[3], y = s * o[3], z = o[4]
        var x1 = x * os.cy + z * os.sy
        var z1 = -x * os.sy + z * os.cy
        var y2 = y * os.cx - z1 * os.sx
        var z2 = y * os.sx + z1 * os.cx
        // Tangent (heading) through the same tilt.
        var tx1 = -s * os.cy
        var tz1 = s * os.sy
        var ty2 = c * os.cx - tz1 * os.sx
        var pos = Qt.vector3d(x1, z2 + o[2], -y2)
        var rot = Qt.vector3d(0, -Math.atan2(-ty2, tx1) * 180 / Math.PI, 0)
        var ents = os.entries
        for (var k = 0; k < ents.length; k++) {
            ents[k].position = pos
            ents[k].eulerRotation = rot
        }
    }
}

function stepUnits(root, dt) {
    if (dt <= 0)
        return
    stepOrbits(root)
    var specs = root.unitAnimSpecs
    if (!specs || !specs.length)
        return
    var stepDt = Math.min(0.05, dt)
    for (var i = 0; i < specs.length; i++) {
        var sp = specs[i]
        var e = sp.entry
        if (!e)
            continue
        var nx = finiteCoord(e.position.x + sp.vx * stepDt, e.position.x)
        var ny = Math.max(-7.5, finiteCoord(e.position.y + sp.vy * stepDt, e.position.y))
        var nz = finiteCoord(e.position.z + sp.vz * stepDt, e.position.z)
        e.position = Qt.vector3d(nx, ny, nz)
    }
}

function liveEntryCountFromLists(root) {
    var n = 0
    var keys = Object.keys(root.lists)
    for (var i = 0; i < keys.length; i++) {
        var insts = root.lists[keys[i]].instances || []
        n += insts.length
    }
    if (root.particleList && root.particleList.instances)
        n += root.particleList.instances.length
    if (root.conduitList && root.conduitList.instances)
        n += root.conduitList.instances.length
    return n
}
