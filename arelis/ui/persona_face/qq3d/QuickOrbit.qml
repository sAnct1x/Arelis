// The Filament orbit on the GPU (ARELIS_SURFACE=quick, slice 2): the ring and its load-time
// growth out of her hub, the four strands of the current, the dust, and the hub threads, as
// ShaderEffects over the void. No Python per frame: OrbitState (quick_surface.py) carries the
// geometry and the weather and emits on change; this file eases the weather and runs the clock
// on a FrameAnimation, as FilamentField.tick does, and takes a 1 s sync of the sim's clock so
// the beads, stems and tethers the Python worker still paints (the overlay) stay on the path.
// The orbit tree (Iris's v11b) stands for the ring in every state: fibers, roots and floor
// link (tree.vert) with their glow (glow.vert) over the floor pool (pool.vert), light packets
// as travelling dots (pulse.vert) and node flares (flare.vert), all moving on `flow`, seconds
// of calm time. Thinking and speaking only brighten the packets; the tree never fades out.
import QtQuick

Item {
    id: orbit
    required property QtObject st
    // Where the .qsb files are (orbit_shaders.py): the package's on most platforms; on D3D11 a
    // cache with bytecode built off the GUI thread, and "" (nothing drawn) until it is built.
    property string shaders: "orbit/"
    function sh(name) { return shaders === "" ? "" : shaders + name; }
    visible: !!st && st.active && shaders !== ""

    property real time: 0
    property real form: 0
    property real speed: 0.08
    property real pulse: 0
    property real warm: 0
    property real words: 0
    property real dustClock: 0
    property real flow: 0
    readonly property real flowRate: 0.26
    readonly property real idleFlowRate: 0.14
    // The packets' clock: the calm 15 s loop, and a 4 s loop while she thinks or speaks, so
    // every tile (all six crown tiles and reality) gets a packet within a few seconds of a
    // reply starting, not only the two or three whose turn falls in it.
    property real packetFlow: 0
    property real packetRate: flowRate
    readonly property real idlePacketRate: 0.11
    readonly property real generatingRate: 1.5
    property real interactionBoost: 0.0
    Behavior on interactionBoost { NumberAnimation { duration: 450; easing.type: Easing.InOutSine } }
    readonly property real wake: Math.max(0.0, Math.min(1.0, Math.max(form, words, interactionBoost)))
    // The tree stands in every state (idle, thinking, speaking); form only brightens its packets.
    readonly property real treeOn: 1
    property real ringGrow: 0
    // The node flares (the ring round each tile) and the pulses (which light reality's orb)
    // fade in on the tile titles' own value (OrbitState.titleShow = FilamentField.title_show),
    // never on this file's ring clock, which can settle seconds before the field's does.
    readonly property real nodeShow: st ? st.titleShow : 0
    property real clockErr: 0
    property bool synced: false
    property bool clockRunning: true  // a still (a comparison grab) freezes the clock
    property real presenceTick: 1.0
    readonly property real ringScale: {
        const g = Math.max(0, Math.min(1, ringGrow));
        return g * g * (3 - 2 * g);
    }
    readonly property real speakHead: (time * 0.14) % 1.0
    readonly property real pulseT: (Math.sin(time * 1.15) * 0.5 + 0.5) * pulse
        + Math.pow(Math.max(0, Math.sin(time * 1.55)), 8) * words * 0.85

    property int fpsFrames: 0
    property real fpsSpan: 0

    function ease(cur, want, dt, sec) {
        return cur + (want - cur) * (1 - Math.exp(-dt / Math.max(0.05, sec)));
    }

    function step(raw) {
        if (!st)
            return; // its surface is being torn down: orbitState is already gone
        fpsFrames += 1;
        fpsSpan += raw;
        if (fpsSpan >= 5.0) {
            st.reportFps(Math.round(fpsFrames / fpsSpan));
            fpsFrames = 0;
            fpsSpan = 0;
        }
        const dt = Math.min(0.05, Math.max(0, raw));
        const phase = st.ringPhase;
        if (phase === "grow")
            ringGrow = Math.min(1, ringGrow + dt / st.ringGrowSeconds);
        else if (phase === "wait")
            ringGrow = 0;
        else
            ringGrow = 1;
        const want = st.target;  // form, speed, pulse, warm, words
        form = ease(form, want[0], dt, 1.85);
        speed = ease(speed, want[1], dt, 1.1);
        pulse = ease(pulse, want[2], dt, 0.9);
        warm = ease(warm, want[3], dt, 1.2);
        words = ease(words, want[4], dt, 0.8);
        const fix = clockErr * Math.min(1, dt * 3);
        clockErr -= fix;
        time += dt * speed * 1.7 + fix;
        dustClock += dt * (0.007 + speed * 0.016);
        // flow runs at FLOW_RATE of real time when active, slowing down smoothly when idle.
        const activeFlow = idleFlowRate + (flowRate - idleFlowRate) * wake;
        flow = (flow + dt * activeFlow) % 600.0;  // a whole number of loops, so the wrap is seamless
        const gen = st.weather === "think" || st.weather === "speak";
        const calmPacket = idlePacketRate + (flowRate - idlePacketRate) * wake;
        packetRate = ease(packetRate, gen ? generatingRate : calmPacket, dt, 0.5);
        packetFlow = (packetFlow + dt * packetRate) % 600.0;
    }

    function takeSync() {
        const s = st.sync;  // time, form, speed, pulse, warm, words
        if (!s || s.length < 6)
            return;
        if (!synced || Math.abs(s[0] - time) > 0.5) {
            time = s[0];
            clockErr = 0;
            synced = true;
        } else if (Math.abs(s[0] - time) < 0.15) {
            clockErr = 0;
        } else {
            clockErr = s[0] - time;
        }
        form = s[1]; speed = s[2]; pulse = s[3]; warm = s[4]; words = s[5];
    }

    Connections {
        target: orbit.st
        function onSyncChanged() { orbit.takeSync(); }
        function onRingPhaseChanged() { orbit.ringGrow = orbit.st.ringGrow; }
    }
    Component.onCompleted: { if (!st) return; takeSync(); ringGrow = st.ringPhase === "" ? 1 : st.ringGrow; }

    FrameAnimation {
        running: orbit.visible && orbit.clockRunning
        onTriggered: orbit.step(frameTime * orbit.presenceTick)
    }

    component Layer: ShaderEffect {
        anchors.fill: parent
        property real time: orbit.time
        property real form: orbit.form
        property real warm: orbit.warm
        property real pulseT: orbit.pulseT
        property real words: orbit.words
        property real speakHead: orbit.speakHead
        property real ringScale: orbit.ringScale
        property real fullHalf: orbit.st.fullHalf
        property real listenHalf: orbit.st.listenHalf
        property real fadeMargin: orbit.st.fadeMargin
        property real strand: 0
        property real dustClock: orbit.dustClock
        property real speed: orbit.speed
        property real hasHub: orbit.st.hasHub ? 1 : 0
        property real pad0: 0
        property size view: Qt.size(orbit.width, orbit.height)
        property point hub: orbit.st.hub
        property vector4d ring: orbit.st.ring
        property color ice: orbit.st.ice
        property color gold: orbit.st.gold
        property color coreColor: orbit.st.core
        property vector4d tree: orbit.st.tree
        property point feet: orbit.st.feet
        property point reality: orbit.st.reality
        property real flow: orbit.flow
        property real packetFlow: orbit.packetFlow
        property real treeOn: orbit.treeOn
        fragmentShader: orbit.sh("line.frag.qsb")
    }

    component InactiveLayer: ShaderEffect {
        visible: orbit.treeOn < 0.999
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
        property size view: Qt.size(0, 0)
        property point hub: Qt.point(0, 0)
        property vector4d ring: Qt.vector4d(0, 0, 0, 0)
        property color ice: "black"
        property color gold: "black"
        property color coreColor: "black"
        property vector4d tree: Qt.vector4d(0, 0, 0, 0)
        property point feet: Qt.point(0, 0)
        property point reality: Qt.point(-1, -1)
        property real flow: 0
        property real packetFlow: 0
        property real treeOn: 1
        fragmentShader: orbit.sh("line.frag.qsb")
    }

    Repeater {
        model: 4
        InactiveLayer {
            required property int index
            strand: index
            mesh: GridMesh { resolution: Qt.size(192, 1) }
            vertexShader: orbit.sh("strand.vert.qsb")
        }
    }

    Layer {
        objectName: "orbitPool"
        opacity: 0.18 + 0.24 * orbit.wake
        vertexShader: orbit.sh("pool.vert.qsb")
        fragmentShader: orbit.sh("pool.frag.qsb")
    }

    Layer {
        objectName: "orbitTreeGlow"
        opacity: 0.20 + 0.35 * orbit.wake
        mesh: GridMesh { resolution: Qt.size(24 * 64 - 1, 1) }
        vertexShader: orbit.sh("glow.vert.qsb")
        fragmentShader: orbit.sh("glow.frag.qsb")
    }

    // The tree's four fiber quarters, drawn straight into the frame in item order. They used
    // to be cached in ShaderEffectSources, one quarter regrabbed per frame. A grab of a source
    // that changed asks Qt for one more frame (QSGRhiLayer::scheduleUpdate), and in this
    // QQuickWidget that is a whole second render and composite 5 ms later: two per tick.
    Layer {
        id: fibers0
        objectName: "orbitTree"
        opacity: 0.30 + 0.35 * orbit.wake
        strand: 0
        mesh: GridMesh { resolution: Qt.size(49152 / 4 - 1, 1) }
        vertexShader: orbit.sh("tree.vert.qsb")
    }
    Layer {
        id: fibers1
        objectName: "orbitTree1"
        opacity: 0.30 + 0.35 * orbit.wake
        strand: 1
        mesh: GridMesh { resolution: Qt.size(49152 / 4 - 1, 1) }
        vertexShader: orbit.sh("tree.vert.qsb")
    }
    Layer {
        id: fibers2
        objectName: "orbitTree2"
        opacity: 0.30 + 0.35 * orbit.wake
        strand: 2
        mesh: GridMesh { resolution: Qt.size(49152 / 4 - 1, 1) }
        vertexShader: orbit.sh("tree.vert.qsb")
    }
    Layer {
        id: fibers3
        objectName: "orbitTree3"
        opacity: 0.30 + 0.35 * orbit.wake
        strand: 3
        mesh: GridMesh { resolution: Qt.size(49152 / 4 - 1, 1) }
        vertexShader: orbit.sh("tree.vert.qsb")
    }
    Layer {
        objectName: "orbitDust"
        opacity: 0.008 + 0.012 * orbit.wake
        mesh: GridMesh { resolution: Qt.size(4 * 1100 - 1, 1) }
        vertexShader: orbit.sh("dust.vert.qsb")
        fragmentShader: orbit.sh("dust.frag.qsb")
    }

    Repeater {
        model: 3
        InactiveLayer {
            required property int index
            visible: orbit.st.hasHub && orbit.treeOn < 0.999
            strand: index
            mesh: GridMesh { resolution: Qt.size(48, 1) }
            vertexShader: orbit.sh("thread.vert.qsb")
        }
    }

    Layer {
        objectName: "orbitFlares"
        opacity: orbit.nodeShow * (0.52 + 0.48 * orbit.wake)
        mesh: GridMesh { resolution: Qt.size(4 * 7 - 1, 1) }
        vertexShader: orbit.sh("flare.vert.qsb")
        fragmentShader: orbit.sh("flare.frag.qsb")
    }

    Layer {
        objectName: "orbitPulses"
        opacity: orbit.nodeShow * (0.22 + 0.78 * orbit.wake)
        mesh: GridMesh { resolution: Qt.size(4 * (11 * 6 + 36 * 3) - 1, 1) }
        vertexShader: orbit.sh("pulse.vert.qsb")
        fragmentShader: orbit.sh("dust.frag.qsb")
    }
}
