// The window's bottom layer under ARELIS_SURFACE=quick (quick_surface.py): the void, the
// Filament orbit drawn on the GPU (QuickOrbit.qml: ring, strands, dust, hub threads), the
// Python worker's layer of what is not ported yet (beads, stems, tethers, the reality orbit:
// an image, added as the old paint added it, never read back), and the slot her avatar scene
// (Avatar.qml) is parented into at her panel's rect.
import QtQuick

Rectangle {
    id: surface
    property color voidColor: "transparent"
    property string orbitSource: ""
    // Where the worker's image sits (window px): it covers only the beads, stems and tethers.
    property rect orbitRect: Qt.rect(0, 0, width, height)
    // Night and Sodium: the room's atmosphere (the window's own paint would be punched out).
    property string backdropSource: ""
    // Live float32 Navier-Stokes rolling-smoke dye texture (aether_fluid.py)
    property string fluidSource: ""
    // Her latest frame (quick_surface.py set_figure): her scene renders on its own thread, so
    // her load and pipeline compile never block the window's GUI thread.
    property string figureSource: ""
    // True from her scene's attach until she is posed (quick_surface.py): a calm breathing
    // light where she will stand, so a cold start (her model, the pipeline compile) reads as
    // her arriving, not as a frozen window.
    property bool loading: false
    // The orbit's shader folder (QuickOrbit.shaders, set by quick_surface.py).
    property string orbitShaders: "orbit/"
    // 1 while the Sentinels window is closed; 0.2 while it is open (Iris fade).
    property real presenceOpacity: 1.0
    property real presenceTick: 1.0
    property real fluidAuraBoost: 0.0
    Behavior on fluidAuraBoost { NumberAnimation { duration: 700; easing.type: Easing.InOutSine } }
    property point tendrilSource: Qt.point(-1, -1)
    property point handPoint: Qt.point(-1, -1)
    property bool tendrilActive: false
    property real tendrilIntensity: 1.0
    property string tendrilStyle: "et_point"
    property real tendrilProgress: -1.0
    color: voidColor

    Image {
        objectName: "backdrop"
        anchors.fill: parent
        source: surface.backdropSource
        visible: surface.backdropSource !== ""
        cache: false
        smooth: false
        fillMode: Image.Stretch
    }

    Image {
        id: fluidImage
        objectName: "fluidImage"
        anchors.fill: parent
        source: surface.fluidSource
        visible: false
        cache: false
        smooth: true
        fillMode: Image.Stretch
    }

    // Real-time GPU-shaded Navier-Stokes rolling smoke flowing across the whole sanctuary
    // behind the Filament tree and Arelis.
    ShaderEffect {
        objectName: "fluidBack"
        anchors.fill: parent
        opacity: surface.presenceOpacity
        visible: surface.fluidSource !== "" && fluidImage.status === Image.Ready
                 && surface.orbitShaders !== "" && !!orbitState && orbitState.active
        property variant dyeTex: fluidImage
        fragmentShader: surface.orbitShaders === "" ? "" : surface.orbitShaders + "fluid_display.frag.qsb"
        property real uTime: orbitGpu.flow
        property real uEnergy: Math.max(0.22, Math.min(1.5, 0.38 + orbitGpu.form * 0.65 + orbitGpu.pulseT * 0.45 + surface.fluidAuraBoost))
        property real uAspect: width / Math.max(1, height)
        property size uDyeTexel: Qt.size(1.0 / 640.0, 1.0 / 360.0)
        property point uHer: Qt.point(
            orbitState && orbitState.hasHub && width > 0 ? orbitState.hub.x / width : 0.82,
            orbitState && orbitState.hasHub && height > 0 ? orbitState.hub.y / height : 0.56
        )
        property point uTreeBase: Qt.point(
            orbitState && width > 0 ? orbitState.tree.x / width : 0.34,
            orbitState && height > 0 ? orbitState.tree.y / height : 0.94
        )
        property point uTreeCrown: Qt.point(
            orbitState && width > 0 ? orbitState.tree.z / width : 0.34,
            orbitState && height > 0 ? orbitState.tree.w / height : 0.48
        )
        property color uIce: orbitState ? orbitState.ice : "#cbbaff"
        property color uGold: orbitState ? orbitState.gold : "#6a3ce8"
        property color uCore: orbitState ? orbitState.core : "#ffffff"
    }

    QuickOrbit {
        id: orbitGpu
        objectName: "orbitGpu"
        anchors.fill: parent
        st: orbitState
        shaders: surface.orbitShaders
        opacity: surface.presenceOpacity
        presenceTick: surface.presenceTick
        interactionBoost: surface.tendrilActive ? 0.55 : 0.0
    }

    Image {
        id: overlayImage
        objectName: "orbit"
        x: surface.orbitRect.x; y: surface.orbitRect.y
        width: surface.orbitRect.width; height: surface.orbitRect.height
        source: surface.orbitSource
        visible: false
        cache: false
        smooth: false
        fillMode: Image.Stretch
    }

    ShaderEffect {
        objectName: "orbitOverlay"
        x: surface.orbitRect.x; y: surface.orbitRect.y
        width: surface.orbitRect.width; height: surface.orbitRect.height
        opacity: surface.presenceOpacity
        visible: surface.orbitSource !== "" && overlayImage.status === Image.Ready
                 && surface.orbitShaders !== ""
        property variant source: overlayImage
        fragmentShader: surface.orbitShaders === "" ? "" : surface.orbitShaders + "overlay.frag.qsb"
        // The rest of the block overlay.frag shares with the orbit layers (unused there).
        property real time: 0
        property real form: 0
        property real warm: 0
        property real pulseT: 0
        property real words: 0
        property real speakHead: 0
        property real ringScale: 1
        property real fullHalf: 0
        property real listenHalf: 0
        property real fadeMargin: 0
        property real strand: 0
        property real dustClock: 0
        property real speed: 0
        property real hasHub: 0
        property real pad0: 0
        property size view: Qt.size(width, height)
        property point hub: Qt.point(0, 0)
        property vector4d ring: Qt.vector4d(0, 0, 0, 0)
        property color ice: "black"
        property color gold: "black"
        property color coreColor: "black"
        // The rest of common.glsl's block: unbound, each warned "does not have a matching
        // property" at load.
        property vector4d tree: Qt.vector4d(0, 0, 0, 0)
        property point feet: Qt.point(0, 0)
        property real flow: 0
        property real treeOn: 0
        property point reality: Qt.point(-1, -1)
        property real packetFlow: 0
    }

    Item {
        id: slot
        objectName: "avatarSlot"
        opacity: surface.presenceOpacity
        visible: false
        Image {
            objectName: "figure"
            anchors.fill: parent
            source: surface.figureSource
            visible: surface.figureSource !== ""
            cache: false
            smooth: true
            fillMode: Image.Stretch
        }
    }

    // Delicate foreground pass of the exact same live Navier-Stokes rolling smoke wrapping
    // right across her hips, thighs, and shoulders (never over her face!).
    ShaderEffect {
        objectName: "fluidFront"
        anchors.fill: parent
        opacity: surface.presenceOpacity
        visible: surface.fluidSource !== "" && fluidImage.status === Image.Ready
                 && surface.orbitShaders !== "" && !!orbitState && orbitState.active
                 && slot.visible
        property variant dyeTex: fluidImage
        fragmentShader: surface.orbitShaders === "" ? "" : surface.orbitShaders + "fluid_wrap.frag.qsb"
        property real uTime: orbitGpu.flow
        property real uEnergy: Math.max(0.22, Math.min(1.5, 0.38 + orbitGpu.form * 0.65 + orbitGpu.pulseT * 0.45 + surface.fluidAuraBoost))
        property real uAspect: width / Math.max(1, height)
        property size uDyeTexel: Qt.size(1.0 / 640.0, 1.0 / 360.0)
        property point uHer: Qt.point(
            orbitState && orbitState.hasHub && width > 0 ? orbitState.hub.x / width : 0.82,
            orbitState && orbitState.hasHub && height > 0 ? orbitState.hub.y / height : 0.56
        )
        property point uTreeBase: Qt.point(
            orbitState && width > 0 ? orbitState.tree.x / width : 0.34,
            orbitState && height > 0 ? orbitState.tree.y / height : 0.94
        )
        property point uTreeCrown: Qt.point(
            orbitState && width > 0 ? orbitState.tree.z / width : 0.34,
            orbitState && height > 0 ? orbitState.tree.w / height : 0.48
        )
        property color uIce: orbitState ? orbitState.ice : "#cbbaff"
        property color uGold: orbitState ? orbitState.gold : "#6a3ce8"
        property color uCore: orbitState ? orbitState.core : "#ffffff"
    }

    QuickTendril {
        objectName: "livingTendril"
        anchors.fill: parent
        opacity: surface.presenceOpacity
        visible: progress > 0.008 && sourcePoint.x >= 0 && targetPoint.x >= 0
                 && surface.orbitShaders !== "" && !!orbitState && orbitState.active
        shaders: surface.orbitShaders
        sourcePoint: surface.tendrilSource
        targetPoint: surface.handPoint.x >= 0
            ? surface.handPoint
            : Qt.point(orbitState && orbitState.hasHub ? orbitState.hub.x : width * 0.80,
                       orbitState && orbitState.hasHub ? orbitState.hub.y : height * 0.56)
        active: surface.tendrilActive
        intensity: surface.tendrilIntensity
        reachStyle: surface.tendrilStyle
        externalProgress: surface.tendrilProgress
        flow: orbitGpu.flow
        ice: orbitState ? orbitState.ice : "#cbbaff"
        gold: orbitState ? orbitState.gold : "#6a3ce8"
        coreColor: orbitState ? orbitState.core : "#ffffff"
    }

    Item {
        id: loadingState
        objectName: "loadingState"
        x: slot.x; y: slot.y; width: slot.width; height: slot.height
        opacity: surface.loading ? 1 : 0
        visible: opacity > 0.01
        Behavior on opacity { NumberAnimation { duration: 900; easing.type: Easing.InOutSine } }
        property real breath: 0
        SequentialAnimation on breath {
            running: loadingState.visible
            loops: Animation.Infinite
            NumberAnimation { from: 0; to: 1; duration: 2400; easing.type: Easing.InOutSine }
            NumberAnimation { from: 1; to: 0; duration: 2400; easing.type: Easing.InOutSine }
        }
        Repeater {
            model: 3
            Rectangle {
                readonly property real r: 26 + index * 22 + loadingState.breath * (10 + index * 8)
                x: loadingState.width * 0.5 - r
                y: loadingState.height * 0.46 - r
                width: r * 2; height: r * 2; radius: r
                color: "transparent"
                border.width: 1.2
                border.color: Qt.rgba(0.66, 0.56, 1.0, (0.42 - index * 0.11) * (0.55 + 0.45 * loadingState.breath))
            }
        }
        Rectangle {
            readonly property real r: 7 + loadingState.breath * 3
            x: loadingState.width * 0.5 - r
            y: loadingState.height * 0.46 - r
            width: r * 2; height: r * 2; radius: r
            color: Qt.rgba(0.86, 0.80, 1.0, 0.55 + 0.4 * loadingState.breath)
        }
        Text {
            objectName: "loadingText"
            anchors.horizontalCenter: parent.horizontalCenter
            y: loadingState.height * 0.46 + 96
            text: "She is waking up"
            color: Qt.rgba(0.80, 0.74, 1.0, 0.45 + 0.35 * loadingState.breath)
            font.pixelSize: 15
            font.letterSpacing: 1.5
        }
    }
}
