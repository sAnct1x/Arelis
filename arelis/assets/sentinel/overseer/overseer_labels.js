.pragma library

function _finiteNum(v, fallback) {
    var n = Number(v)
    var fb = (fallback === undefined) ? 0 : fallback
    if (n !== n || n === Infinity || n === -Infinity)
        return fb
    return n
}

// Edge sources sit still, so their labels move only with the camera or the
// plate size: re-project on those changes, never per frame.
function projectSourceLabels(root) {
    var specs = root.sourceLabelSpecs || []
    var free = root.freeViewportRect()
    var out = []
    var key = ""
    for (var i = 0; i < specs.length; i++) {
        var sp = specs[i]
        if (!sp)
            continue
        var mapped = root._tryMapFrom3DScene(Qt.vector3d(_finiteNum(sp.x), _finiteNum(sp.y), _finiteNum(sp.z)))
        var sx = mapped ? mapped.x : -1000
        var sy = mapped ? mapped.y : -1000
        // Sit in the black margin outside the oval / hex, not on units
        // that crowd the shell. Push 70 px outward from the orb centre.
        if (mapped && mapped.z > 0) {
            var oc = root._tryMapFrom3DScene(root.orbCentre)
            if (oc) {
                var dx = sx - oc.x, dy = sy - oc.y
                var L = Math.sqrt(dx * dx + dy * dy) || 1
                sx = sx + dx / L * 130
                sy = sy + dy / L * 70
            }
            // Label is a ~140x44 column centred on sx, starting 14 px below sy.
            var lw = 140, lh = 48
            sx = Math.max(free.x + lw * 0.5 + 8, Math.min(free.x + free.width - lw * 0.5 - 8, sx))
            sy = Math.max(free.y + 8, Math.min(free.y + free.height - lh - 22, sy))
        }
        sx = Math.round(sx)
        sy = Math.round(sy)
        // mapFrom3DScene z is the distance past the near plane in scene
        // units (negative behind the camera), not a 0..1 depth.
        // A source under a HUD panel stays hidden with its label.
        var visible = !!mapped && mapped.z > 0 && sx > free.x && sy > free.y
            && sx < free.x + free.width && sy < free.y + free.height
        // Gate / core close-ups: keep the source in front of the
        // camera, hide the others so their labels do not land on
        // nearby units or the HUD.
        if (visible && root.cameraDistance < 80) {
            var tgt = Qt.vector3d(root.cameraTargetX, root.cameraTargetY, root.cameraTargetZ)
            var ddx = _finiteNum(sp.x) - tgt.x
            var ddy = _finiteNum(sp.y) - tgt.y
            var ddz = _finiteNum(sp.z) - tgt.z
            if (Math.sqrt(ddx * ddx + ddy * ddy + ddz * ddz) > 28)
                visible = false
        }
        var row = {
            id: sp.id || ("src-" + i),
            label: sp.label || "",
            hot: !!sp.hot,
            color: sp.color || "#8fd3ff",
            status: sp.status || (sp.hot ? "fetching" : "idle"),
            sx: sx,
            sy: sy,
            visible: visible
        }
        key += row.id + ":" + row.label + ":" + row.hot + ":" + row.status + ":" + sx + ":" + sy + ":" + visible + "|"
        out.push(row)
    }
    if (key === root.sourceLabelKey)
        return
    root.sourceLabelKey = key
    root.sourceLabelScreen = out
    projectOrbLabels(root)
}

// HUD keep-out rects in view pixels (OverseerHud.qml: margins 2 percent, header 72, inspector 360 wide,
// legend 250 x 165 bottom-left, dispatch bar 96 tall centred, replay strip 60). 8 px clearance.
function hudKeepOut(root) {
    var mx = Math.round(root.width * 0.02), my = Math.round(root.height * 0.02), pad = 8
    var out = [{ x0: 0, y0: 0, x1: root.width, y1: my + 72 + pad }]
    if (root.showInspector && root.selectedUnitId)
        out.push({ x0: root.width - mx - 360 - pad, y0: my + 72, x1: root.width, y1: root.height })
    out.push({ x0: 0, y0: root.height - my - 60 - 165 - pad, x1: mx + 250 + pad, y1: root.height })
    out.push({ x0: root.width * 0.5 - 420, y0: root.height - my - 60 - 96 - pad, x1: root.width * 0.5 + 420, y1: root.height })
    out.push({ x0: 0, y0: root.height - my - 60, x1: root.width, y1: root.height })
    return out
}

function rectHitsCircle(r, c, rad) {
    var nx = Math.min(Math.max(c.x, r.x0), r.x1)
    var ny = Math.min(Math.max(c.y, r.y0), r.y1)
    var dx = nx - c.x, dy = ny - c.y
    return dx * dx + dy * dy < rad * rad
}

function rectHitsRect(a, b, pad) {
    pad = pad === undefined ? 4 : pad
    return !(a.x1 + pad <= b.x0 || b.x1 + pad <= a.x0 || a.y1 + pad <= b.y0 || b.y1 + pad <= a.y0)
}

function labelFree(r, keep, cx, cy, rects, beads) {
    if (rectHitsCircle(r, { x: cx, y: cy }, keep))
        return false
    var i
    for (i = 0; i < rects.length; i++) {
        if (rectHitsRect(r, rects[i], 4))
            return false
    }
    for (i = 0; i < beads.length; i++) {
        if (rectHitsCircle(r, { x: beads[i].x, y: beads[i].y }, beads[i].r))
            return false
    }
    return true
}

function ringScreenPoints(root, tilt, radius, n, spinDeg) {
    var pts = []
    for (var i = 0; i <= n; i++) {
        var a = 2 * Math.PI * i / n
        var w = root.ringWorld(tilt, spinDeg || 0, radius, a)
        var m = root._tryMapFrom3DScene(w)
        if (m)
            pts.push({ x: m.x, y: m.y, z: m.z, a: a })
    }
    return pts
}

function shellScreen(root) {
    var cam = root.cameraWorldPos()
    var c = root.orbCentre
    var dx = cam.x - c.x, dy = cam.y - c.y, dz = cam.z - c.z
    var dist = Math.sqrt(dx * dx + dy * dy + dz * dz)
    var f = Math.max(1, root.height) / (2 * Math.tan(17.5 * Math.PI / 180))
    var denom = Math.sqrt(Math.max(dist * dist - root.orbRadius * root.orbRadius, 1e-6))
    var rs = f * root.orbRadius / denom
    var mapped = root._tryMapFrom3DScene(c)
    return {
        rs: rs,
        keep: rs * 1.04 + 4,
        cx: mapped ? mapped.x : root.width / 2,
        cy: mapped ? mapped.y : root.height / 2
    }
}

function ellipsize(text, maxGlyphs) {
    var s = String(text || "")
    if (s.length <= maxGlyphs)
        return s
    return s.substring(0, Math.max(0, maxGlyphs - 1)).replace(/\s+$/, "") + "..."
}

function projectOrbLabels(root) {
    var shell = shellScreen(root)
    // fix-c05bb78 #9: the big block layout is for core focus only; in unit focus the orb is a backdrop.
    var closeUp = shell.rs >= 90 && root.coreMode
    var key
    if (!closeUp) {
        // Overview labels sit on the silhouette equator; hover only.
        key = "o|" + root.toolsCount + "|" + root.memoryCount + "|" + Math.round(shell.rs) + "|" + Math.round(root.cameraDistance * 10) + "|" + Math.round(root.width) + "x" + Math.round(root.height) + "|" + (root.orbHovered ? "h" : "n")
    } else {
        key = "c|" + root.toolsCount + "|" + root.memoryCount + "|" + (root.orbResults || []).length + "|" + Math.round(shell.rs) + "|" + Math.round(root.cameraDistance * 10) + "|" + Math.round(root.memorySpin) + "|" + Math.round(root.toolsSpin)
    }
    if (key === root.orbLabelKey)
        return
    root.orbLabelComputeCount += 1
    var blocks = [], leaders = [], dots = [], chips = [], glyphs = [], screen = []
    var rects = hudKeepOut(root), beadGlows = []
    var nKeep = rects.length
    var tp = ringScreenPoints(root, root.toolsTiltEuler(), root.toolsRingRadius, 180, 0)
    var mp = ringScreenPoints(root, root.memoryTiltEuler(), root.memoryRingRadius, 180, 0)
    if (!tp.length || !mp.length) {
        if (root.orbLabelKey !== "empty") {
            root.orbLabelKey = "empty"
            root.orbLabelBlocks = []; root.orbLeaders = []; root.orbDots = []; root.orbChips = []; root.orbGlyphs = []; root.orbLabelScreen = []
        }
        return
    }
    var i
    if (!closeUp) {
        function plate(id, text, ax, ay, dx, dy) {
            var sz = root.measureText(text, root.glyphFontFamily, 15)
            var W = sz.w + 18, H = sz.h + 12
            var r = { x0: ax + dx - W, y0: ay + dy - H / 2, x1: ax + dx, y1: ay + dy + H / 2 }
            var guard = 0
            while (!labelFree(r, shell.keep, shell.cx, shell.cy, rects, beadGlows) && guard < 40) {
                r = { x0: r.x0 - 8, y0: r.y0, x1: r.x1 - 8, y1: r.y1 }
                guard++
            }
            var midY = (r.y0 + r.y1) / 2
            leaders.push({ id: id + "Leader", x1: ax, y1: ay, x2: r.x1, y2: midY })
            dots.push({ id: id + "Dot", x: ax, y: ay })
            blocks.push({ id: id, text: text, x: r.x0, y: r.y0, w: W, h: H, kind: "chip" })
            rects.push(r)
            screen.push({ id: id, text: text, color: "#e8dcfb", sx: Math.round((r.x0 + r.x1) / 2), sy: Math.round(midY), visible: true })
        }
        if (root.orbHovered) {
            var ogap = 0.15 * shell.rs
            plate("memory", "Memory · " + root.memoryCount + " from last chat", shell.cx - shell.rs - ogap, shell.cy, 0, 0)
            var tw = root.measureText("Tools · " + root.toolsCount + " running", root.glyphFontFamily, 15)
            plate("tools", "Tools · " + root.toolsCount + " running", shell.cx + shell.rs + ogap, shell.cy, tw.w + 18, 0)
        }
    } else {
        var tn = Math.max(root.toolsCount, 1)
        for (i = 0; i < root.toolsCount; i++) {
            var ang = root.toolPhase + i * 2 * Math.PI / tn
            var bw = root.ringWorld(root.toolsTiltEuler(), root.toolsSpin, root.toolsRingRadius, ang)
            var bm = root._tryMapFrom3DScene(bw)
            if (bm)
                beadGlows.push({ x: bm.x, y: bm.y, r: 34 })
        }
        var gap = 0.22 * shell.rs
        var axp = { x: shell.cx + shell.rs + gap, y: shell.cy }
        var toolsTitle = root.measureText("Tools", root.hudSansFamily, 25)
        var toolsStatus = root.measureText(root.toolsCount + " running", root.hudSansFamily, 18)
        var tW = Math.max(toolsTitle.w, toolsStatus.w)
        var tH = toolsTitle.h + toolsStatus.h
        var tb = { x0: axp.x, y0: axp.y - tH / 2, x1: axp.x + tW, y1: axp.y + tH / 2 }
        var guard = 0
        while (!labelFree(tb, shell.keep, shell.cx, shell.cy, rects, beadGlows) && guard < 40) {
            tb = { x0: tb.x0 + 6, y0: tb.y0 - 4, x1: tb.x1 + 6, y1: tb.y1 - 4 }
            guard++
        }
        blocks.push({
            id: "tools", kind: "block", x: tb.x0, y: tb.y0,
            w: tW, h: tH, title: "Tools", status: root.toolsCount + " running",
            titleSize: 25, statusSize: 18, titleColor: "#ffffff", statusColor: "#cdb2f7"
        })
        leaders.push({ id: "toolsLeader", x1: shell.cx + shell.rs, y1: shell.cy, x2: tb.x0 - 3, y2: shell.cy })
        rects.push(tb)
        screen.push({ id: "tools", text: "Tools " + root.toolsCount + " running", color: "#ffffff", sx: Math.round((tb.x0 + tb.x1) / 2), sy: Math.round((tb.y0 + tb.y1) / 2), visible: true })

        var bxp = { x: shell.cx - shell.rs - gap, y: shell.cy }
        var memTitle = root.measureText("Memory", root.hudSansFamily, 25)
        var memStatus = root.measureText(root.memoryCount + " from last chat", root.hudSansFamily, 18)
        var mW = Math.max(memTitle.w, memStatus.w)
        var mH = memTitle.h + memStatus.h
        var mb = { x0: bxp.x - mW, y0: bxp.y - mH / 2, x1: bxp.x, y1: bxp.y + mH / 2 }
        blocks.push({
            id: "memory", kind: "block", x: mb.x0, y: mb.y0, align: "right",
            w: mW, h: mH, title: "Memory", status: root.memoryCount + " from last chat",
            titleSize: 25, statusSize: 18, titleColor: "#ffffff", statusColor: "#cdb2f7"
        })
        leaders.push({ id: "memoryLeader", x1: shell.cx - shell.rs, y1: shell.cy, x2: mb.x1 + 3, y2: shell.cy })
        rects.push(mb)
        screen.push({ id: "memory", text: "Memory " + root.memoryCount + " from last chat", color: "#ffffff", sx: Math.round((mb.x0 + mb.x1) / 2), sy: Math.round(shell.cy), visible: true })

        var names = root.orbTools || []
        for (i = 0; i < Math.min(root.toolsCount, names.length || root.toolsCount); i++) {
            var nm = (names[i] && names[i].id) ? names[i].id : ("tool-" + i)
            var a2 = root.toolPhase + i * 2 * Math.PI / tn
            var ww = root.ringWorld(root.toolsTiltEuler(), root.toolsSpin, root.toolsRingRadius, a2)
            var sm = root._tryMapFrom3DScene(ww)
            if (!sm)
                continue
            if (Math.hypot(sm.x - shell.cx, sm.y - shell.cy) < shell.keep + 8)
                continue
            var sz = root.measureText(nm, root.glyphFontFamily, 16)
            var W = sz.w + 16, H = sz.h + 8
            var side = sm.x >= shell.cx ? 1 : -1
            var cands = [], dys = [-26, 26, -46, 46], pushes = [22, 36, 54], di, pi
            for (di = 0; di < dys.length; di++) {
                for (pi = 0; pi < pushes.length; pi++) {
                    var x0 = side > 0 ? sm.x + pushes[pi] : sm.x - pushes[pi] - W
                    cands.push({ x0: x0, y0: sm.y + dys[di] - H / 2, x1: x0 + W, y1: sm.y + dys[di] + H / 2 })
                }
            }
            var chosen = cands[0]
            for (pi = 0; pi < cands.length; pi++) {
                if (labelFree(cands[pi], shell.keep, shell.cx, shell.cy, rects, beadGlows)) {
                    chosen = cands[pi]
                    break
                }
            }
            chips.push({ id: "chip_" + nm, text: nm, x: chosen.x0, y: chosen.y0, w: W, h: H })
            leaders.push({
                id: "chipLeader_" + nm,
                x1: sm.x + side * 6, y1: sm.y,
                x2: side > 0 ? chosen.x0 : chosen.x1,
                y2: (chosen.y0 + chosen.y1) / 2
            })
            rects.push(chosen)
        }

        if (root.resultsFade > 0.001 && (root.orbResults || []).length) {
            var rp = ringScreenPoints(root, root.resultsTiltEuler(), root.resultsRadius, 360, 0)
            layoutResultTitles(root, root.orbResults, rp, shell, rects, beadGlows, tp.concat(mp), glyphs)
        }
    }
    // Drop any label still touching the HUD or the frame edge (with its leader and dot) instead of overlapping.
    var kept = [], dropped = ({})
    for (i = 0; i < blocks.length; i++) {
        var bk = blocks[i]
        var br = { x0: bk.x, y0: bk.y, x1: bk.x + (bk.w || 0), y1: bk.y + (bk.h || 0) }
        var bad = br.x0 < 0 || br.y0 < 0 || br.x1 > root.width || br.y1 > root.height
        for (var hk = 0; hk < nKeep && !bad; hk++)
            if (rectHitsRect(br, rects[hk], 0)) bad = true
        if (bad) dropped[bk.id] = true
        else kept.push(bk)
    }
    blocks = kept
    leaders = leaders.filter(function (q) { return !dropped[String(q.id).replace("Leader", "")] })
    dots = dots.filter(function (q) { return !dropped[String(q.id).replace("Dot", "")] })
    chips = chips.filter(function (q) {
        var cr = { x0: q.x, y0: q.y, x1: q.x + q.w, y1: q.y + q.h }
        for (var hk2 = 0; hk2 < nKeep; hk2++) if (rectHitsRect(cr, rects[hk2], 0)) { dropped[q.id] = true; return false }
        return cr.x0 >= 0 && cr.y0 >= 0 && cr.x1 <= root.width && cr.y1 <= root.height
    })
    leaders = leaders.filter(function (q) { return !dropped[String(q.id).replace("chipLeader_", "chip_")] })
    screen = screen.filter(function (q) { return !dropped[q.id] })
    root.orbLabelKey = key
    root.orbLabelBlocks = blocks
    root.orbLeaders = leaders
    root.orbDots = dots
    root.orbChips = chips
    root.orbGlyphs = glyphs
    root.orbLabelScreen = screen
}

function layoutResultTitles(root, titles, rp, shell, rects, beads, obst, glyphs) {
    if (!rp.length)
        return
    var L = [0]
    var i
    for (i = 1; i < rp.length; i++)
        L.push(L[i - 1] + Math.hypot(rp[i].x - rp[i - 1].x, rp[i].y - rp[i - 1].y))
    function at(sv) {
        var j = 1
        while (j < L.length && L[j] < sv)
            j++
        j = Math.max(1, Math.min(L.length - 1, j))
        var t = (sv - L[j - 1]) / Math.max(L[j] - L[j - 1], 1e-6)
        var p = { x: rp[j - 1].x + (rp[j].x - rp[j - 1].x) * t, y: rp[j - 1].y + (rp[j].y - rp[j - 1].y) * t }
        var ang = Math.atan2(rp[j].y - rp[j - 1].y, rp[j].x - rp[j - 1].x)
        return { p: p, ang: ang, j: j }
    }
    function pickIndex(tx, upper) {
        var best = -1, bestD = 1e9
        for (var k = 0; k < rp.length; k++) {
            if ((rp[k].y < shell.cy) !== upper)
                continue
            var d = Math.abs(rp[k].x - tx)
            if (d < bestD) { bestD = d; best = k }
        }
        return best
    }
    var tries = [], fxs = [-1.62, 1.62, -1.85, 1.85, -1.4, 1.4, -0.45, 0.45, -1.1, 1.1, 0.0], fi
    for (fi = 0; fi < fxs.length; fi++) {
        tries.push({ fx: fxs[fi], upper: true })
        tries.push({ fx: fxs[fi], upper: false })
    }
    var used = {}
    for (var ti = 0; ti < titles.length; ti++) {
        var txt = ellipsize(titles[ti], 34)
        for (var tr = 0; tr < tries.length; tr++) {
            var tag = tries[tr].fx + ":" + tries[tr].upper
            if (used[tag])
                continue
            var idx = pickIndex(shell.cx + tries[tr].fx * shell.rs, tries[tr].upper)
            if (idx < 0)
                continue
            var fontPx = 17
            var fwd = rp[Math.min(idx + 3, rp.length - 1)].x - rp[Math.max(idx - 3, 0)].x >= 0
            var tw = root.measureText(txt, root.glyphFontFamily, fontPx).w
            var s0 = fwd ? (L[idx] - tw / 2) : (L[idx] + tw / 2)
            var cur = 0, boxes = [], letters = [], ok = true, ci
            for (ci = 0; ci < txt.length; ci++) {
                var ch = txt.charAt(ci)
                var cw = root.measureText(ch, root.glyphFontFamily, fontPx).w
                var loc = at(s0 + (cur + cw / 2) * (fwd ? 1 : -1))
                cur += cw
                var angDeg = (fwd ? loc.ang : loc.ang + Math.PI) * 180 / Math.PI
                letters.push({ ch: ch, x: loc.p.x, y: loc.p.y, rot: angDeg, w: cw })
                boxes.push({ x0: loc.p.x - cw, y0: loc.p.y - fontPx, x1: loc.p.x + cw, y1: loc.p.y + fontPx * 0.4 })
            }
            for (ci = 0; ci < boxes.length; ci++) {
                if (rectHitsCircle(boxes[ci], { x: shell.cx, y: shell.cy }, shell.keep)
                        || !labelFree(boxes[ci], 0, shell.cx, shell.cy, rects, beads)) {
                    ok = false
                    break
                }
                for (var oi = 0; oi < obst.length; oi++) {
                    var op = obst[oi]
                    if (op.x >= boxes[ci].x0 - 4 && op.x <= boxes[ci].x1 + 4
                            && op.y >= boxes[ci].y0 - 4 && op.y <= boxes[ci].y1 + 4) {
                        ok = false
                        break
                    }
                }
                if (!ok)
                    break
            }
            if (!ok)
                continue
            used[tag] = true
            var union = boxes[0]
            for (ci = 1; ci < boxes.length; ci++) {
                union = {
                    x0: Math.min(union.x0, boxes[ci].x0), y0: Math.min(union.y0, boxes[ci].y0),
                    x1: Math.max(union.x1, boxes[ci].x1), y1: Math.max(union.y1, boxes[ci].y1)
                }
            }
            rects.push(union)
            for (ci = 0; ci < letters.length; ci++) {
                glyphs.push({
                    id: "result_" + ti + "_" + ci,
                    text: letters[ci].ch, x: letters[ci].x, y: letters[ci].y, rot: letters[ci].rot
                })
            }
            break
        }
    }
}
