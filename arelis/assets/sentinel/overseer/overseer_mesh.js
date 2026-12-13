.pragma library

function _finiteNum(v, fallback) {
    var n = Number(v)
    var fb = (fallback === undefined) ? 0 : fallback
    if (n !== n || n === Infinity || n === -Infinity)
        return fb
    return n
}

function _finiteCoord(v, fallback) {
    var n = _finiteNum(v, fallback)
    var fb = (fallback === undefined) ? 0 : fallback
    if (Math.abs(n) > 48)
        return fb
    return n
}

function updateResultsOrbit(root) {
    var cap = root.resultsRingAuthored
    var inner = Number.POSITIVE_INFINITY
    var bands = root.bandSpecs || []
    for (var i = 0; i < bands.length; i++) {
        if (bands[i].caste !== "sanitizer")
            continue
        var lanes = bands[i].lanes || []
        for (var j = 0; j < lanes.length; j++)
            inner = Math.min(inner, _finiteNum(lanes[j].r, inner))
    }
    var r = cap
    if (inner !== Number.POSITIVE_INFINITY)
        r = Math.min(cap, inner - 1.0)
    root.resultsRadius = r
    // Fade the results orbit out under 5.0 m so it does not collide
    // with a tight sanitizer band (about 50 units).
    if (r >= 5.0)
        root.resultsFade = 1.0
    else if (r <= 4.0)
        root.resultsFade = 0.0
    else
        root.resultsFade = (r - 4.0) / 1.0
    rebuildOrbOrnaments(root)
}

function _orbPushTorus(pos, nrm, col, uv, idx, radius, tube, partId) {
    var segs = 128
    var tubeSegs = 10
    var base = pos.length
    var i, j
    for (i = 0; i < segs; i++) {
        var theta = i / segs * Math.PI * 2
        var ct = Math.cos(theta)
        var st = Math.sin(theta)
        for (j = 0; j < tubeSegs; j++) {
            var phi = j / tubeSegs * Math.PI * 2
            var cp = Math.cos(phi)
            var sp = Math.sin(phi)
            var rr = radius + tube * cp
            pos.push(Qt.vector3d(rr * ct, tube * sp, rr * st))
            nrm.push(Qt.vector3d(cp * ct, sp, cp * st))
            col.push(Qt.vector4d(1, 1, 1, partId))
            uv.push(Qt.vector2d(i / segs, 0))
        }
    }
    for (i = 0; i < segs; i++) {
        var i0 = base + i * tubeSegs
        var i1 = base + ((i + 1) % segs) * tubeSegs
        for (j = 0; j < tubeSegs; j++) {
            var j1 = (j + 1) % tubeSegs
            idx.push(i0 + j, i1 + j, i1 + j1)
            idx.push(i0 + j, i1 + j1, i0 + j1)
        }
    }
}

function _orbPushSphere(pos, nrm, col, uv, idx, cx, cy, cz, radius, partId) {
    var slices = 8
    var stacks = 6
    var base = pos.length
    var i, j
    for (i = 0; i <= stacks; i++) {
        var v = i / stacks
        var phi = v * Math.PI
        var sp = Math.sin(phi), cp = Math.cos(phi)
        for (j = 0; j <= slices; j++) {
            var u = j / slices
            var th = u * Math.PI * 2
            var ct = Math.cos(th), st = Math.sin(th)
            var nx = sp * ct, ny = cp, nz = sp * st
            pos.push(Qt.vector3d(cx + radius * nx, cy + radius * ny, cz + radius * nz))
            nrm.push(Qt.vector3d(nx, ny, nz))
            col.push(Qt.vector4d(1, 1, 1, partId))
            uv.push(Qt.vector2d(u, 0))
        }
    }
    var stride = slices + 1
    for (i = 0; i < stacks; i++) {
        for (j = 0; j < slices; j++) {
            var a = base + i * stride + j
            var b = a + stride
            idx.push(a, b, a + 1)
            idx.push(a + 1, b, b + 1)
        }
    }
}

function rebuildOrbOrnaments(root) {
    var key = "motes|" + root.memoryCount
    if (key === root.orbOrnamentKey && root.orbOrnamentPositions && root.orbOrnamentPositions.length)
        return
    root.orbOrnamentKey = key
    var pos = [], nrm = [], col = [], uv = [], idx = []
    var i, n
    n = Math.min(root.memoryCount, 48)
    var moteR = 2.444, moteRad = 0.075
    for (i = 0; i < n; i++) {
        var y = 1.0 - 2.0 * (i + 0.5) / Math.max(n, 1)
        var rr = Math.sqrt(Math.max(0.0, 1.0 - y * y))
        var a = 2.399963 * i
        _orbPushSphere(pos, nrm, col, uv, idx,
                       rr * Math.cos(a) * moteR, y * moteR, rr * Math.sin(a) * moteR,
                       moteRad, 3)
    }
    root.orbOrnamentPositions = pos
    root.orbOrnamentNormals = nrm
    root.orbOrnamentColors = col
    root.orbOrnamentUvs = uv
    root.orbOrnamentIndexes = idx
}

function buildStarMesh(root) {
    if (root.starPositions && root.starPositions.length)
        return
    // One ProceduralMesh draw for all three parallax layers. A small
    // LCG (same seed per layer) places the 1,000 stars in the authored
    // ranges; the vertex shader applies starDrift * rate. Built as a
    // mesh instead of an InstanceList so the shader can compile
    // without instancing built-ins.
    function lcg(state) {
        // Numerical Recipes LCG, 32-bit.
        state[0] = (state[0] * 1664525 + 1013904223) >>> 0
        return state[0] / 4294967296
    }
    var pos = []
    var col = []
    var uv0 = []
    var uv1 = []
    var idx = []
    var layers = root.starLayers
    var base = 0
    var corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]]
    for (var li = 0; li < layers.length; li++) {
        var layer = layers[li]
        var state = [layer.seed >>> 0]
        var from = layer.from, to = layer.to
        for (var i = 0; i < layer.count; i++) {
            var ux = lcg(state), uy = lcg(state), uz = lcg(state), uc = lcg(state), up = lcg(state)
            var ox = from.x + (to.x - from.x) * ux
            var oy = from.y + (to.y - from.y) * uy
            var oz = from.z + (to.z - from.z) * uz
            var r0 = 0xa4 / 255, g0 = 0x73 / 255, b0 = 0xf0 / 255
            var r1 = 0xd2 / 255, g1 = 0xb9 / 255, b1 = 0xf8 / 255
            var tint = Qt.rgba(r0 + (r1 - r0) * uc, g0 + (g1 - g0) * uc, b0 + (b1 - b0) * uc, 1)
            var px = layer.px0 + (layer.px1 - layer.px0) * up
            for (var c = 0; c < 4; c++) {
                var cx = corners[c][0], cy = corners[c][1]
                pos.push(Qt.vector3d(ox + cx * 0.01, oy + cy * 0.01, oz))
                col.push(tint)
                uv0.push(Qt.vector2d(cx, cy))
                uv1.push(Qt.vector2d(px, layer.rate))
            }
            idx.push(base, base + 1, base + 2, base, base + 2, base + 3)
            base += 4
        }
    }
    root.starPositions = pos
    root.starColors = col
    root.starUv0s = uv0
    root.starUv1s = uv1
    root.starIndexes = idx
}

function updateBeadScales(root) {
    var cam = root.cameraWorldPos()
    var dir = root.cameraDirection()
    var ang = root.pxAngle()
    function pushList(list, radius, minPx) {
        var rows = list || []
        for (var i = 0; i < rows.length; i++) {
            var e = rows[i]
            if (!e)
                continue
            var isMem = (list === root.memoryBeadList.instances || list === root.liveByKey["__memBeads"])
            var w = root.ringWorld(
                isMem ? root.memoryTiltEuler() : root.toolsTiltEuler(),
                isMem ? root.memorySpin : root.toolsSpin,
                Math.sqrt(e.position.x * e.position.x + e.position.z * e.position.z),
                Math.atan2(e.position.z, e.position.x)
            )
            var depth = Math.max((w.x - cam.x) * dir.x + (w.y - cam.y) * dir.y + (w.z - cam.z) * dir.z, 0.1)
            var s = Math.max(radius, minPx * ang * depth)
            e.scale = Qt.vector3d(s, s, s)
            var comp = (radius / s) * (radius / s)
            e.customData = Qt.vector4d(comp, 0, 0, 0)
        }
    }
    pushList(root.liveByKey["__memBeads"] || [], root.memoryBeadRadius, 2.0)
    pushList(root.liveByKey["__toolBeads"] || [], root.toolsBeadRadius, 2.5)
}

function linearVec(hex) {
    var c = Qt.color(hex)
    return Qt.vector3d(Math.pow(c.r, 2.2), Math.pow(c.g, 2.2), Math.pow(c.b, 2.2))
}

function blenderTilt(tx, ty) {
    // BAND-SPEC Rx(tx)*Ry(ty) in Blender axes (Y first). Blender Y is Qt -Z.
    // Qt Quick 3D applies eulerRotation as z, then x, then y.
    return Qt.vector3d(tx * 180 / Math.PI, 0, -ty * 180 / Math.PI)
}

function applyOrb(root, orb) {
    root.memoryCount = Math.max(0, Math.floor(_finiteNum(orb.memoryCount, 0)))
    root.memoryLabel = orb.memoryLabel || ("Memory · " + root.memoryCount + " from last chat")
    root.toolsCount = Math.max(0, Math.floor(_finiteNum(orb.toolsCount, 0)))
    root.toolsLabel = orb.toolsLabel || ("Tools " + root.toolsCount + " running")
    var arc = orb.toolsLitArc
    if (arc && arc.length >= 3)
        root.toolsLitArc = Qt.vector3d(_finiteNum(arc[0], 0), _finiteNum(arc[1], 0), _finiteNum(arc[2], 2))
    else
        root.toolsLitArc = Qt.vector3d(0, 0, 2)
    var energy = _finiteNum(orb.energy, 0.3)
    if (energy < 0.3)
        energy = 0.3
    if (energy > 1.0)
        energy = 1.0
    root.orbEnergy = energy
    var tools = []
    var src = orb.tools || []
    for (var ti = 0; ti < src.length; ti++) {
        if (typeof src[ti] === "string")
            tools.push({ id: src[ti], elapsed: 0, timeout: 20 })
        else if (src[ti])
            tools.push({
                id: String(src[ti].id || src[ti].name || ("tool-" + ti)),
                elapsed: _finiteNum(src[ti].elapsed, 0),
                timeout: _finiteNum(src[ti].timeout, 20)
            })
    }
    root.orbTools = tools
    var results = []
    var rs = orb.results || []
    for (var ri = 0; ri < rs.length; ri++) {
        if (rs[ri])
            results.push(String(rs[ri]))
    }
    root.orbResults = results
    updateResultsOrbit(root)
}

function fillSourceEntries(root, rows) {
    root.ensureLists()
    root.releaseList("__sources", root.sourceList)
    var entries = []
    for (var i = 0; i < (rows || []).length; i++) {
        var row = rows[i]
        var e = root.acquireEntry()
        e.position = Qt.vector3d(_finiteNum(row.x), _finiteNum(row.y), _finiteNum(row.z))
        e.eulerRotation = Qt.vector3d(0, 0, 0)
        var sc = _finiteNum(row.scale, 1.0)
        e.scale = Qt.vector3d(sc, sc, sc)
        e.color = row.color || "#8fd3ff"
        e.customData = Qt.vector4d(_finiteNum(row.lit, 0.15), _finiteNum(row.open, 0), 0, i)
        entries.push(e)
    }
    root.sourceList.instances = entries
    root.liveByKey["__sources"] = entries
}

function _gateV(root, i) {
    var g = (root.gateList || [])[i]
    if (!g) return Qt.vector4d(0, 0, 0, 0)
    return Qt.vector4d(_finiteNum(g.x, 0), _finiteNum(g.y, 0.5), _finiteNum(g.z, 0), _finiteNum(g.r, 1.7))
}

function _gateC(root, i) {
    var g = (root.gateList || [])[i]
    if (!g) return Qt.vector4d(0, 0, 0, 0)
    var c = Qt.color(g.color || "#a78bfa")
    return Qt.vector4d(Math.pow(c.r, 2.2), Math.pow(c.g, 2.2), Math.pow(c.b, 2.2), _finiteNum(g.halo, 0.015))
}

function fillBeadEntries(root) {
    root.ensureLists()
    root.releaseList("__memBeads", root.memoryBeadList)
    root.releaseList("__toolBeads", root.toolBeadList)
    var mem = [], tools = []
    var i, SPARK_R = 1.352
    var src = root.orbTools || []
    function sparkPos(i, deg) {
        var ax = Qt.vector3d(0.8 * Math.sin(2.399963 * i), 1.0, 0.8 * Math.cos(2.399963 * i))
        var al = Math.sqrt(ax.x * ax.x + ax.y * ax.y + ax.z * ax.z) || 1
        ax = Qt.vector3d(ax.x / al, ax.y / al, ax.z / al)
        var tmp = Math.abs(ax.y) < 0.9 ? Qt.vector3d(1, 0, 0) : Qt.vector3d(0, 0, 1)
        var b1 = Qt.vector3d(ax.y * tmp.z - ax.z * tmp.y, ax.z * tmp.x - ax.x * tmp.z, ax.x * tmp.y - ax.y * tmp.x)
        var l1 = Math.sqrt(b1.x * b1.x + b1.y * b1.y + b1.z * b1.z) || 1
        b1 = Qt.vector3d(b1.x / l1, b1.y / l1, b1.z / l1)
        var b2 = Qt.vector3d(ax.y * b1.z - ax.z * b1.y, ax.z * b1.x - ax.x * b1.z, ax.x * b1.y - ax.y * b1.x)
        var ang = deg * Math.PI / 180 + 2.1 * i
        return Qt.vector3d(b1.x * Math.cos(ang) * SPARK_R + b2.x * Math.sin(ang) * SPARK_R,
                           b1.y * Math.cos(ang) * SPARK_R + b2.y * Math.sin(ang) * SPARK_R,
                           b1.z * Math.cos(ang) * SPARK_R + b2.z * Math.sin(ang) * SPARK_R)
    }
    function addSpark(pos, sc, gain) {
        var f = root.acquireEntry()
        f.position = Qt.vector3d(root.orbCentre.x + pos.x, root.orbCentre.y + pos.y, root.orbCentre.z + pos.z)
        f.scale = Qt.vector3d(sc, sc, sc)
        f.color = Qt.rgba(1.0 * gain / 0.75, 0.851 * gain / 0.75, 0.627 * gain / 0.75, 1)
        f.customData = Qt.vector4d(1, 0, 0, 0)
        tools.push(f)
    }
    for (i = 0; i < Math.min(root.toolsCount, 8); i++) {
        var to = src[i] || ({})
        var elapsed = _finiteNum(to.elapsed, 0), timeout = Math.max(_finiteNum(to.timeout, 20), 0.01)
        var g0 = 0.75 * (1.0 + 0.5 * elapsed / timeout)
        var base = root.toolsSpin
        addSpark(sparkPos(i, base), 0.10, g0)
        addSpark(sparkPos(i, base - 9), 0.075, 0.55)
        addSpark(sparkPos(i, base - 18), 0.05, 0.28)
    }
    root.memoryBeadList.instances = mem
    root.toolBeadList.instances = tools
    root.liveByKey["__memBeads"] = mem
    root.liveByKey["__toolBeads"] = tools
    updateBeadScales(root)
}

function _hexPts(R) {
    var out = []
    for (var k = 0; k < 6; k++) {
        var a = Math.PI / 6 + k * Math.PI / 3
        out.push([0.0, R * Math.sin(a), R * Math.cos(a)])
    }
    return out
}

function _ensureGateMeshes(root) {
    if (root.gateFramePositions && root.gateFramePositions.length)
        return
    var Ro = 1.7 * 1.28, Ri = 1.7, dep = 0.55
    var Ho = _hexPts(Ro), Hi = _hexPts(Ri)
    var V = [], F = []
    var side, i, s, k
    for (s = 0; s < 2; s++) {
        side = s === 0 ? -dep / 2 : dep / 2
        for (i = 0; i < 6; i++) V.push(Qt.vector3d(side, Ho[i][1], Ho[i][2]))
        for (i = 0; i < 6; i++) V.push(Qt.vector3d(side, Hi[i][1], Hi[i][2]))
    }
    function quad(a, b, c, d) { F.push(a, b, c, a, c, d) }
    for (k = 0; k < 6; k++) {
        var k2 = (k + 1) % 6
        for (var base = 0; base <= 12; base += 12)
            quad(base + k, base + k2, base + 6 + k2, base + 6 + k)
        quad(k, k2, 12 + k2, 12 + k)
        quad(6 + k, 18 + k, 18 + k2, 6 + k2)
    }
    root.gateFramePositions = V; root.gateFrameIndexes = F
    var Vb = [], Fb = []
    for (k = 0; k < 6; k++) {
        var a = Hi[k], b = Hi[(k + 1) % 6]
        var pts = [[a[1], a[2]], [b[1], b[2]], [0, 0]]
        var off = Vb.length
        var x0 = 0.04 * (k % 2)
        for (var z = 0; z < 2; z++) {
            for (i = 0; i < 3; i++)
                Vb.push(Qt.vector3d(x0 + z * 0.08, pts[i][0], pts[i][1]))
        }
        Fb.push(off, off+1, off+2, off+3, off+5, off+4)
        Fb.push(off, off+3, off+4, off, off+4, off+1)
        Fb.push(off+1, off+4, off+5, off+1, off+5, off+2)
        Fb.push(off+2, off+5, off+3, off+2, off+3, off)
    }
    root.gateBladePositions = Vb; root.gateBladeIndexes = Fb
    var Vp = [Qt.vector3d(0, 0, 0)], Fp = [], segs = 24
    for (i = 0; i < segs; i++) {
        var ang = 2 * Math.PI * i / segs
        Vp.push(Qt.vector3d(0, Ri * 0.94 * Math.sin(ang), Ri * 0.94 * Math.cos(ang)))
        Fp.push(0, 1 + i, 1 + ((i + 1) % segs))
    }
    root.gatePortalPositions = Vp; root.gatePortalIndexes = Fp
    var Vl = [], Fl = []
    var yy = 0.18, zz = Ri, xx0 = dep / 2 + 0.02, xx1 = dep / 2 + 0.16
    var corners = [Qt.vector3d(xx0,-yy,-zz),Qt.vector3d(xx0,yy,-zz),Qt.vector3d(xx0,yy,zz),Qt.vector3d(xx0,-yy,zz),
                   Qt.vector3d(xx1,-yy,-zz),Qt.vector3d(xx1,yy,-zz),Qt.vector3d(xx1,yy,zz),Qt.vector3d(xx1,-yy,zz)]
    for (i = 0; i < 8; i++) Vl.push(corners[i])
    var faces = [[0,1,2,3],[4,7,6,5],[0,4,5,1],[1,5,6,2],[2,6,7,3],[3,7,4,0]]
    for (i = 0; i < faces.length; i++) {
        var q = faces[i]
        Fl.push(q[0], q[1], q[2], q[0], q[2], q[3])
    }
    root.gateLockPositions = Vl; root.gateLockIndexes = Fl
}

function fillGateInstances(root) {
    _ensureGateMeshes(root)
    root.ensureLists()
    root.releaseList("__gateFrames", root.gateFrameList)
    root.releaseList("__gateBlades", root.gateBladeList)
    root.releaseList("__gatePortals", root.gatePortalList)
    root.releaseList("__gateLocks", root.gateLockList)
    var frames = [], blades = [], portals = [], locks = []
    var gates = root.gateList || []
    for (var i = 0; i < gates.length; i++) {
        var g = gates[i]
        var th = _finiteNum(g.theta, 0)
        var deg = th * 180 / Math.PI
        var pos = Qt.vector3d(_finiteNum(g.x, 0), _finiteNum(g.y, 0.5), _finiteNum(g.z, 0))
        var col = g.edgeColor || g.color || "#a78bfa"
        var op = Math.max(0, Math.min(1, _finiteNum(g.open, 1)))
        var e = root.acquireEntry()
        e.position = pos
        e.eulerRotation = Qt.vector3d(0, deg, 0)
        e.scale = Qt.vector3d(1, 1, 1)
        e.color = col
        e.customData = Qt.vector4d(op, g.blocked ? 1 : 0, _finiteNum(g.edgeGain, 0.45), 0)
        frames.push(e)
        if (op < 0.98) {
            var b = root.acquireEntry()
            b.position = pos
            b.eulerRotation = Qt.vector3d(0, deg, 0)
            // shrink blades toward open: scale XY toward 1-op
            var sc = Math.max(0.08, 1.0 - op)
            b.scale = Qt.vector3d(1, sc, sc)
            b.color = col
            b.customData = Qt.vector4d(op, 0, 0, 0)
            blades.push(b)
        }
        if (op > 0.05 && _finiteNum(g.portal, 0) > 0.001 && !g.blocked) {
            var p = root.acquireEntry()
            p.position = pos
            p.eulerRotation = Qt.vector3d(0, deg, 0)
            p.scale = Qt.vector3d(1, 1, 1)
            p.color = g.color || col
            p.customData = Qt.vector4d(op, _finiteNum(g.portal, 0.05), _finiteNum(g.waveK, 18), _finiteNum(g.wavePh, 0))
            portals.push(p)
        }
        if (g.blocked || g.locked) {
            for (var sgn = -1; sgn <= 1; sgn += 2) {
                var l = root.acquireEntry()
                l.position = pos
                l.eulerRotation = Qt.vector3d(0, deg, sgn * 45)
                l.scale = Qt.vector3d(1, 1, 1)
                l.color = "#cbd0db"
                l.customData = Qt.vector4d(0, 1, 0, 0)
                locks.push(l)
            }
        }
    }
    root.gateFrameList.instances = frames
    root.gateBladeList.instances = blades
    root.gatePortalList.instances = portals
    root.gateLockList.instances = locks
    root.liveByKey["__gateFrames"] = frames
    root.liveByKey["__gateBlades"] = blades
    root.liveByKey["__gatePortals"] = portals
    root.liveByKey["__gateLocks"] = locks
    // Push gate uniforms onto the barrier material via root properties consumed below.
    root._gateUniformTick = (root._gateUniformTick || 0) + 1
}

function _tubeSeg(pos, idx, a, b, radius, sides) {
    var dx = b.x - a.x, dy = b.y - a.y, dz = b.z - a.z
    var len = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1
    var fx = dx / len, fy = dy / len, fz = dz / len
    var upx = 0, upy = 1, upz = 0
    if (Math.abs(fy) > 0.9) { upx = 1; upy = 0 }
    var pxx = upy * fz - upz * fy, pxy = upz * fx - upx * fz, pxz = upx * fy - upy * fx
    var pl = Math.sqrt(pxx * pxx + pxy * pxy + pxz * pxz) || 1
    pxx /= pl; pxy /= pl; pxz /= pl
    var qx = fy * pxz - fz * pxy, qy = fz * pxx - fx * pxz, qz = fx * pxy - fy * pxx
    var base = pos.length, s, t, ang
    for (t = 0; t <= 1; t++) {
        var px = t === 0 ? a.x : b.x, py = t === 0 ? a.y : b.y, pz = t === 0 ? a.z : b.z
        for (s = 0; s < sides; s++) {
            ang = 2 * Math.PI * s / sides
            var cx = Math.cos(ang), sy = Math.sin(ang)
            pos.push(Qt.vector3d(
                px + (pxx * cx + qx * sy) * radius,
                py + (pxy * cx + qy * sy) * radius,
                pz + (pxz * cx + qz * sy) * radius))
        }
    }
    for (s = 0; s < sides; s++) {
        var s2 = (s + 1) % sides
        idx.push(base + s, base + sides + s, base + sides + s2)
        idx.push(base + s, base + sides + s2, base + s2)
    }
}

function _linkPxRadius(root, world) {
    // World radius that covers 2.0 px on the overview plate (width = 2r).
    var cam = root.cameraWorldPos()
    var dx = world.x - cam.x, dy = world.y - cam.y, dz = world.z - cam.z
    var fwd = cameraForward(root)
    var depth = Math.max(1.0, dx * fwd.x + dy * fwd.y + dz * fwd.z)
    var fpx = Math.max(1, root.height) / (2.0 * Math.tan(17.5 * Math.PI / 180.0))
    return depth / fpx
}

function cameraForward(root) {
    var p = root.cameraPitch * Math.PI / 180.0
    return Qt.vector3d(0, -Math.sin(p), -Math.cos(p))
}

function rebuildLinkMesh(root) {
    var pos = [], idx = [], gpos = [], gidx = []
    var links = root.harvestLinks || []
    for (var i = 0; i < links.length; i++) {
        var L = links[i]
        var a = Qt.vector3d(_finiteNum(L.sx, 0), _finiteNum(L.sy, 0), _finiteNum(L.sz, 0))
        var c = Qt.vector3d(_finiteNum(L.cx, 0), _finiteNum(L.cy, 0), _finiteNum(L.cz, 0))
        var b = Qt.vector3d(_finiteNum(L.ex, 0), _finiteNum(L.ey, 0), _finiteNum(L.ez, 0))
        var mid = Qt.vector3d((a.x + b.x) * 0.5, (a.y + b.y) * 0.5, (a.z + b.z) * 0.5)
        var r = Math.max(_finiteNum(L.radius, 0.06), _linkPxRadius(root, mid))
        // two segments of the quadratic arc, plus a pulse bead
        var p1 = Qt.vector3d(a.x * 0.25 + c.x * 0.5 + b.x * 0.25,
                             a.y * 0.25 + c.y * 0.5 + b.y * 0.25,
                             a.z * 0.25 + c.z * 0.5 + b.z * 0.25)
        _tubeSeg(pos, idx, a, p1, r, 5)
        _tubeSeg(pos, idx, p1, b, r, 5)
        _tubeSeg(gpos, gidx, a, p1, r * 3.0, 5)
        _tubeSeg(gpos, gidx, p1, b, r * 3.0, 5)
        var u = (root.sceneTime * 0.35 + i * 0.17) % 1
        if (L.inward) u = 1 - u
        var bx = (1-u)*(1-u)*a.x + 2*(1-u)*u*c.x + u*u*b.x
        var by = (1-u)*(1-u)*a.y + 2*(1-u)*u*c.y + u*u*b.y
        var bz = (1-u)*(1-u)*a.z + 2*(1-u)*u*c.z + u*u*b.z
        var bead = Qt.vector3d(bx, by, bz)
        var off = Qt.vector3d(bx + 0.04, by, bz)
        _tubeSeg(pos, idx, bead, off, r * 1.8, 6)
    }
    root.linkPositions = pos
    root.linkIndexes = idx
    root.linkGlowPositions = gpos
    root.linkGlowIndexes = gidx
}

function fillEyeGlints(root) {
    root.ensureLists()
    root.releaseList("__memBeads", root.memoryBeadList)
    var out = []
    if (root.coreMode) {
        root.memoryBeadList.instances = out
        root.liveByKey["__memBeads"] = out
        return
    }
    var cam = root.cameraWorldPos()
    var recs = root.instanceRecords || ({})
    var keys = Object.keys(recs)
    var pxA = 0.6306 / Math.max(1, root.height)
    for (var i = 0; i < keys.length; i++) {
        var rec = recs[keys[i]]
        if (!rec || String(rec.modelKey).indexOf(":head") < 0)
            continue
        var lod = 2
        if (String(rec.modelKey).indexOf(":0:") >= 0) lod = 0
        else if (String(rec.modelKey).indexOf(":1:") >= 0) lod = 1
        if (lod === 0)
            continue
        // Use the clamped head position (finiteCoord already applied in
        // fillUnitEntry). unitPositionOf can still hold the raw sim
        // coordinate, which would park a glint 1000 m off-field.
        var pos = { x: _finiteCoord(rec.x), y: _finiteCoord(rec.y), z: _finiteCoord(rec.z) }
        var sc = _finiteNum(rec.scale, 1.0)
        var q = root.qFromYaw(rec.heading)
        // head-local lens (1.02, 0.03, 0) * scale, rotate by yaw quaternion
        var lx = 1.02 * sc, ly = 0.03 * sc, lz = 0
        var qx = q.x, qy = q.y, qz = q.z, qw = q.w
        // rotate v by q: v + 2*cross(qv, cross(qv,v)+qw*v)
        var ix = qy * lz - qz * ly, iy = qz * lx - qx * lz, iz = qx * ly - qy * lx
        var rx = lx + 2 * (iy * qz - iz * qy + qw * ix)
        var ry = ly + 2 * (iz * qx - ix * qz + qw * iy)
        var rz = lz + 2 * (ix * qy - iy * qx + qw * iz)
        var wx = pos.x + rx, wy = pos.y + ry, wz = pos.z + rz
        var cx = cam.x - wx, cy = cam.y - wy, cz = cam.z - wz
        var cl = Math.sqrt(cx * cx + cy * cy + cz * cz) || 1
        cx /= cl; cy /= cl; cz /= cl
        wx += cx * 0.8 * sc; wy += cy * 0.8 * sc; wz += cz * 0.8 * sc
        var depth = Math.max(cl, 1.0)
        var rad = Math.max(0.19 * sc, root.eyeMinPx * pxA * depth)
        var fwdX = Math.cos(rec.heading * Math.PI / 180), fwdZ = Math.sin(rec.heading * Math.PI / 180)
        // rec.heading may already be radians or degrees; unitTex uses qFromYaw
        var facing = fwdX * cx + fwdZ * cz
        if (typeof rec.heading === "number" && Math.abs(rec.heading) <= 2 * Math.PI + 0.01) {
            fwdX = Math.cos(rec.heading); fwdZ = Math.sin(rec.heading)
            facing = fwdX * cx + fwdZ * cz
        }
        var lodK = lod === 2 ? 1.0 : 0.5
        var threat = String(rec.eye || "") === "#ff2a3c" || String(rec.eye || "").toLowerCase() === "#ff2a3c"
        var peak = (threat ? 2.6 : 0.50) * lodK
        var sm = Math.max(0, Math.min(1, (facing + 0.2) / 0.8))
        sm = sm * sm * (3 - 2 * sm)
        peak *= (0.35 + 0.65 * sm)
        var ec = Qt.color(rec.eye || rec.color || "#ffffff")
        var er = Math.pow(ec.r, 2.2), eg = Math.pow(ec.g, 2.2), eb = Math.pow(ec.b, 2.2)
        var mx = Math.max(er, Math.max(eg, eb, 1e-6))
        er /= mx; eg /= mx; eb /= mx
        var e = root.acquireEntry()
        e.position = Qt.vector3d(wx, wy, wz)
        e.scale = Qt.vector3d(rad, rad, rad)
        e.color = Qt.rgba(Math.min(1, er * peak), Math.min(1, eg * peak), Math.min(1, eb * peak), 1)
        e.customData = Qt.vector4d(1, 0, 0, 0)
        out.push(e)
    }
    root.memoryBeadList.instances = out
    root.liveByKey["__memBeads"] = out
}

function ringPositions(root, radius, tube) {
    var pos = []
    var segs = root.ringSegments
    var tubeSegs = root.ringTubeSegments
    for (var i = 0; i < segs; i++) {
        var theta = i / segs * Math.PI * 2
        var ct = Math.cos(theta)
        var st = Math.sin(theta)
        for (var j = 0; j < tubeSegs; j++) {
            var phi = j / tubeSegs * Math.PI * 2
            var cp = Math.cos(phi)
            var sp = Math.sin(phi)
            var rr = radius + tube * cp
            pos.push(Qt.vector3d(rr * ct, tube * sp, rr * st))
        }
    }
    return pos
}

function ringNormals(root, radius, tube) {
    var nrm = []
    var segs = root.ringSegments
    var tubeSegs = root.ringTubeSegments
    for (var i = 0; i < segs; i++) {
        var theta = i / segs * Math.PI * 2
        var ct = Math.cos(theta)
        var st = Math.sin(theta)
        for (var j = 0; j < tubeSegs; j++) {
            var phi = j / tubeSegs * Math.PI * 2
            var cp = Math.cos(phi)
            var sp = Math.sin(phi)
            nrm.push(Qt.vector3d(cp * ct, sp, cp * st))
        }
    }
    return nrm
}

function ringIndexes(root) {
    var idx = []
    var segs = root.ringSegments
    var tubeSegs = root.ringTubeSegments
    for (var i = 0; i < segs; i++) {
        var i0 = i * tubeSegs
        var i1 = ((i + 1) % segs) * tubeSegs
        for (var j = 0; j < tubeSegs; j++) {
            var j1 = (j + 1) % tubeSegs
            idx.push(i0 + j, i1 + j, i1 + j1)
            idx.push(i0 + j, i1 + j1, i0 + j1)
        }
    }
    return idx
}
