// Living Branch (GPU ShaderEffect): 96 braided gossamer silk fibers + 32 curling side twigs
// + additive mist bloom matching the Filament Tree, synced to Arelis's live reach & hand pose.
import QtQuick

Item {
    id: root
    property string shaders: "orbit/"
    property point sourcePoint: Qt.point(-1, -1)
    property point targetPoint: Qt.point(-1, -1)
    property bool active: false
    property real intensity: 1.0
    property real externalProgress: -1.0
    property real animProgress: 0.0
    property real flow: 0.0
    property string reachStyle: "et_point"
    property color ice: "#cbbaff"
    property color gold: "#6a3ce8"
    property color coreColor: "#ffffff"

    Behavior on animProgress {
        NumberAnimation {
            duration: root.active ? 540 : 420
            easing.type: root.active ? Easing.InOutCubic : Easing.InOutQuad
        }
    }
    onActiveChanged: animProgress = active ? 1.0 : 0.0
    Component.onCompleted: animProgress = active ? 1.0 : 0.0

    readonly property real styleNum: reachStyle === "open_palm" ? 1.0
        : reachStyle === "gentle_grab" ? 2.0
        : reachStyle === "cradle" ? 3.0
        : 0.0
    readonly property real progress: externalProgress >= 0.0
        ? Math.max(0.0, Math.min(1.0, externalProgress))
        : Math.max(0.0, Math.min(1.0, animProgress))
    readonly property real p: progress
    readonly property real bloomAmount: Math.max(0.0, Math.min(1.2, (p - 0.52) / 0.48))
        * (0.65 + 0.35 * Math.min(1.3, intensity))

    visible: shaders !== "" && p > 0.008 && sourcePoint.x >= 0 && targetPoint.x >= 0

    function _bez(a, b, c, d, s) {
        var o = 1.0 - s
        return o * o * o * a + 3 * o * o * s * b + 3 * o * s * s * c + s * s * s * d
    }
    function _spinePoint(s) {
        var dx = targetPoint.x - sourcePoint.x
        var dy = targetPoint.y - sourcePoint.y
        var L = Math.max(1.0, Math.hypot(dx, dy))
        var ux = dx / L, uy = dy / L
        var px = -uy, py = ux
        var lift = Math.min(155.0, Math.max(44.0, L * 0.28))
        var lowBias = Math.abs(styleNum - 2.0) < 0.5 ? 1.25 : 1.0
        var c1x = sourcePoint.x + ux * (L * 0.30) + px * (lift * 0.34) + Math.sin(flow * 0.52) * 5.0
        var c1y = sourcePoint.y + uy * (L * 0.30) + py * (lift * 0.34) - lift * 0.65 * lowBias + Math.cos(flow * 0.44) * 7.0
        var tx = -ux, ty = -uy - 0.32
        var tl = Math.max(1e-4, Math.hypot(tx, ty))
        var c2x = targetPoint.x + (tx / tl) * (L * 0.28) + Math.cos(flow * 0.46) * 4.0
        var c2y = targetPoint.y + (ty / tl) * (L * 0.28) - lift * 0.22 + Math.sin(flow * 0.58) * 6.0
        var t = Math.max(0.0, Math.min(1.0, s))
        return Qt.point(_bez(sourcePoint.x, c1x, c2x, targetPoint.x, t),
                        _bez(sourcePoint.y, c1y, c2y, targetPoint.y, t))
    }

    readonly property point tip: _spinePoint(p)
    readonly property real bloomRadius: (styleNum === 1.0 || styleNum === 3.0) ? 84.0 : 54.0

    ShaderEffect {
        id: fibers
        objectName: "tendrilFibers"
        anchors.fill: parent
        visible: root.visible
        blending: true
        mesh: GridMesh { resolution: Qt.size(3135, 1) }
        property real progress: root.p
        property real intensity: root.intensity
        property real flow: root.flow
        property real styleId: root.styleNum
        property real bloom: root.bloomAmount
        property size view: Qt.size(Math.max(1, root.width), Math.max(1, root.height))
        property point source: root.sourcePoint
        property point target: root.targetPoint
        property color ice: root.ice
        property color gold: root.gold
        property color coreColor: root.coreColor
        vertexShader: root.shaders === "" ? "" : root.shaders + "tendril.vert.qsb"
        fragmentShader: root.shaders === "" ? "" : root.shaders + "tendril_line.frag.qsb"
    }

    ShaderEffect {
        id: tipBloom
        objectName: "tendrilBloom"
        x: root.tip.x - root.bloomRadius
        y: root.tip.y - root.bloomRadius
        width: root.bloomRadius * 2.0
        height: root.bloomRadius * 2.0
        visible: root.visible && root.bloomAmount > 0.01
        blending: true
        property real progress: root.p
        property real intensity: root.intensity
        property real flow: root.flow
        property real styleId: root.styleNum
        property real bloom: root.bloomAmount
        property size view: Qt.size(Math.max(1, root.width), Math.max(1, root.height))
        property point source: root.sourcePoint
        property point target: root.targetPoint
        property color ice: root.ice
        property color gold: root.gold
        property color coreColor: root.coreColor
        fragmentShader: root.shaders === "" ? "" : root.shaders + "tendril_bloom.frag.qsb"
    }
}
