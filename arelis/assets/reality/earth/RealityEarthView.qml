import QtQuick
import QtQuick3D
import Arelis.Reality 1.0

Item {
    id: root
    anchors.fill: parent
    focus: true

    readonly property real globeR: 500.0
    readonly property real earthKm: 6371.0

    // Smooth orbital camera state
    property real camLat: earthCtrl.camLat
    property real camLon: earthCtrl.camLon
    property real camAltKm: 13500.0
    property real camTiltDeg: 0.0

    property real targetLat: earthCtrl.camLat
    property real targetLon: earthCtrl.camLon
    property real targetAltKm: 13500.0
    property real targetTiltDeg: 0.0

    property bool dragging: false
    property bool tilting: false
    property real lastMx: 0
    property real lastMy: 0
    property bool hudVisible: true
    property string hoveredId: ""

    // Camera basis cache for exact 60 FPS 2D label projection & hemisphere culling
    property vector3d _camPos: Qt.vector3d(0, 0, 1500)
    property vector3d _camFwd: Qt.vector3d(0, 0, -1)
    property vector3d _camRight: Qt.vector3d(1, 0, 0)
    property vector3d _camUp: Qt.vector3d(0, 1, 0)
    property real _horizonCos: 0.0
    property real _lastReportedMs: 0

    function llaToVec(latDeg, lonDeg, r) {
        var la = latDeg * Math.PI / 180.0
        var lo = lonDeg * Math.PI / 180.0
        var cl = Math.cos(la)
        return Qt.vector3d(r * cl * Math.sin(lo), r * Math.sin(la), r * cl * Math.cos(lo))
    }

    function updateCamera() {
        var rCam = globeR * (1.0 + Math.max(0.25, camAltKm) / earthKm)
        var pos = llaToVec(camLat, camLon, rCam)
        var target = Qt.vector3d(0, 0, 0)

        // Oblique horizon tilt when zoomed in (keeps target city dead-center)
        if (camTiltDeg > 0.5) {
            var surf = llaToVec(camLat, camLon, globeR)
            var rad = camTiltDeg * Math.PI / 180.0
            var northLat = Math.min(89.0, camLat + Math.sin(rad) * (camAltKm / earthKm) * 28.0)
            target = llaToVec(northLat, camLon, globeR)
            target = Qt.vector3d(
                surf.x * 0.55 + target.x * 0.45,
                surf.y * 0.55 + target.y * 0.45,
                surf.z * 0.55 + target.z * 0.45
            )
        }

        var fx = target.x - pos.x
        var fy = target.y - pos.y
        var fz = target.z - pos.z
        var fl = Math.sqrt(fx*fx + fy*fy + fz*fz) || 1.0
        fx /= fl; fy /= fl; fz /= fl

        // World north up vector (or +Z near poles)
        var ux = 0.0, uy = 1.0, uz = 0.0
        if (Math.abs(fy) > 0.98) { ux = 0.0; uy = 0.0; uz = (camLat >= 0 ? -1.0 : 1.0) }

        // right = normalize(cross(fwd, up))
        var rx = fy * uz - fz * uy
        var ry = fz * ux - fx * uz
        var rz = fx * uy - fy * ux
        var rl = Math.sqrt(rx*rx + ry*ry + rz*rz) || 1.0
        rx /= rl; ry /= rl; rz /= rl

        // true up = cross(right, fwd)
        var tux = ry * fz - rz * fy
        var tuy = rz * fx - rx * fz
        var tuz = rx * fy - ry * fx

        _camPos = pos
        _camFwd = Qt.vector3d(fx, fy, fz)
        _camRight = Qt.vector3d(rx, ry, rz)
        _camUp = Qt.vector3d(tux, tuy, tuz)
        _horizonCos = Math.max(-0.05, (globeR / Math.max(globeR + 1.0, rCam)) - 0.06)

        camera.position = pos
        camera.lookAt(target)
        camera.clipNear = Math.max(0.004, (rCam - globeR) * 0.12)
        camera.clipFar = Math.max(50000.0, rCam * 8.0)
    }

    function projectPoint(wx, wy, wz) {
        // Hemisphere occlusion check against Earth center
        var pLen = Math.sqrt(wx*wx + wy*wy + wz*wz) || 1.0
        var cLen = Math.sqrt(_camPos.x*_camPos.x + _camPos.y*_camPos.y + _camPos.z*_camPos.z) || 1.0
        var cosAng = (wx*_camPos.x + wy*_camPos.y + wz*_camPos.z) / (pLen * cLen)
        if (cosAng < _horizonCos) {
            return { ok: false, x: -1000, y: -1000 }
        }

        var dx = wx - _camPos.x
        var dy = wy - _camPos.y
        var dz = wz - _camPos.z
        var cz = dx * _camFwd.x + dy * _camFwd.y + dz * _camFwd.z
        if (cz <= 0.1) {
            return { ok: false, x: -1000, y: -1000 }
        }
        var cx = dx * _camRight.x + dy * _camRight.y + dz * _camRight.z
        var cy = dx * _camUp.x + dy * _camUp.y + dz * _camUp.z
        var f = (height * 0.5) / Math.tan(camera.fieldOfView * Math.PI / 360.0)
        var sx = width * 0.5 + (cx / cz) * f
        var sy = height * 0.5 - (cy / cz) * f
        var inside = sx >= -40 && sx <= width + 40 && sy >= -40 && sy <= height + 40
        return { ok: inside, x: sx, y: sy }
    }

    Connections {
        target: earthCtrl
        function onFlyToRequested(lat, lon, altKm) {
            root.targetLat = Math.max(-85.0, Math.min(85.0, lat))
            root.targetLon = lon
            root.targetAltKm = Math.max(0.35, Math.min(24000.0, altKm))
            // Pre-warm destination tiles immediately so they are ready on arrival
            earthCtrl.updateCameraView(root.targetLat, root.targetLon, root.targetAltKm)
        }
    }

    // 60 FPS smooth camera damping + tile/feed viewport sync
    Timer {
        interval: 16
        running: true
        repeat: true
        onTriggered: {
            var k = 0.16
            root.camLat += (root.targetLat - root.camLat) * k
            // Shortest-arc longitude damping
            var dlon = ((root.targetLon - root.camLon + 540.0) % 360.0) - 180.0
            root.camLon = ((root.camLon + dlon * k + 540.0) % 360.0) - 180.0
            // Smooth logarithmic altitude easing (no sudden drop or crawl)
            var logCur = Math.log(Math.max(0.25, root.camAltKm))
            var logTgt = Math.log(Math.max(0.25, root.targetAltKm))
            root.camAltKm = Math.exp(logCur + (logTgt - logCur) * k)
            root.camTiltDeg += (root.targetTiltDeg - root.camTiltDeg) * k
            root.updateCamera()

            // Scale arrival tolerance to altitude so street-level tiles only fetch at destination
            var tolDeg = Math.max(0.002, (root.camAltKm / 6371.0) * 12.0)
            var inFlight = Math.abs(logCur - logTgt) > 0.28 || Math.abs(root.targetLat - root.camLat) > tolDeg || Math.abs(dlon) > tolDeg
            var nowMs = Date.now()
            if (!inFlight && nowMs - root._lastReportedMs > 260) {
                root._lastReportedMs = nowMs
                earthCtrl.updateCameraView(root.camLat, root.camLon, root.camAltKm)
            }
        }
    }

    Component.onCompleted: {
        earthCtrl.attachTracksGeometry(tracksGeom)
        earthCtrl.attachBuildingsGeometry(buildingsGeom)
        updateCamera()
    }

    View3D {
        id: view3d
        anchors.fill: parent

        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Color
            clearColor: "#03060c"
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: SceneEnvironment.High
            tonemapMode: SceneEnvironment.TonemapModeFilmic
        }

        PerspectiveCamera {
            id: camera
            fieldOfView: 45
            clipNear: 1.0
            clipFar: 80000.0
        }

        // Deep background starfield
        Model {
            geometry: StarfieldGeometry {}
            materials: CustomMaterial {
                vertexShader: "../solar/shaders/star.vert"
                fragmentShader: "../solar/shaders/star.frag"
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.One
                shadingMode: CustomMaterial.Unshaded
                cullMode: Material.NoCulling
                depthDrawMode: Material.NeverDepthDraw
            }
        }

        // High-precision 256x128 Earth Globe (R=500, eliminates 30.7 km #Sphere sagitta)
        Model {
            id: earthGlobe
            geometry: EarthSphereGeometry {}
            materials: CustomMaterial {
                vertexShader: "shaders/earth_globe.vert"
                fragmentShader: "shaders/earth_globe.frag"
                shadingMode: CustomMaterial.Unshaded
                property TextureInput dayMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.dayMapUrl
                        generateMipmaps: true
                        mipFilter: Texture.Linear
                    }
                }
                property TextureInput nightMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.nightMapUrl
                        generateMipmaps: true
                        mipFilter: Texture.Linear
                    }
                }
                property TextureInput cloudMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.cloudMapUrl
                        generateMipmaps: true
                        mipFilter: Texture.Linear
                    }
                }
                property TextureInput patchMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.patchMapUrl !== "" ? earthCtrl.patchMapUrl : earthCtrl.dayMapUrl
                        generateMipmaps: false
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                    }
                }
                property TextureInput bgPatchMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.bgPatchMapUrl !== "" ? earthCtrl.bgPatchMapUrl : earthCtrl.dayMapUrl
                        generateMipmaps: false
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                    }
                }
                property TextureInput radarMap: TextureInput {
                    texture: Texture {
                        source: earthCtrl.radarMapUrl !== "" ? earthCtrl.radarMapUrl : earthCtrl.dayMapUrl
                        generateMipmaps: false
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                    }
                }
                property vector3d sunDir: earthCtrl.sunDir
                property real cloudDrift: earthCtrl.cloudDrift
                property real showClouds: earthCtrl.showClouds ? 1.0 : 0.0
                property real showGrid: earthCtrl.showGrid ? 1.0 : 0.0
                property real styleMode: earthCtrl.styleMode
                property real patchEnabled: earthCtrl.patchEnabled ? 1.0 : 0.0
                property vector4d patchBounds: earthCtrl.patchBounds
                property real bgPatchEnabled: earthCtrl.bgPatchEnabled ? 1.0 : 0.0
                property vector4d bgPatchBounds: earthCtrl.bgPatchBounds
                property real radarEnabled: earthCtrl.radarEnabled ? 1.0 : 0.0
                property vector4d radarBounds: earthCtrl.radarBounds
            }
        }

        // Soft Rayleigh atmospheric halo shell
        Model {
            source: "#Sphere"
            scale: Qt.vector3d(10.22, 10.22, 10.22)
            materials: CustomMaterial {
                vertexShader: "shaders/earth_globe.vert"
                fragmentShader: "shaders/earth_atmo.frag"
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.One
                cullMode: Material.FrontFaceCulling
                depthDrawMode: Material.NeverDepthDraw
                property vector3d sunDir: earthCtrl.sunDir
            }
        }

        // GPU orbital ground tracks, DVR historical trails & Watch Zone rings
        Model {
            geometry: OrbitCurvesGeometry { id: tracksGeom }
            materials: CustomMaterial {
                vertexShader: "shaders/earth_tracks.vert"
                fragmentShader: "shaders/earth_tracks.frag"
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                cullMode: Material.NoCulling
                depthDrawMode: Material.NeverDepthDraw
            }
        }

        // Native GPU 3D extruded OSM buildings (single draw call)
        Model {
            visible: earthCtrl.showBuildings && earthCtrl.buildingCount > 0
            geometry: EarthBuildingsGeometry { id: buildingsGeom }
            materials: CustomMaterial {
                vertexShader: "shaders/earth_buildings.vert"
                fragmentShader: "shaders/earth_buildings.frag"
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                cullMode: Material.NoCulling
                property vector3d sunDir: earthCtrl.sunDir
            }
        }
    }

    // Mouse / trackpad orbit, zoom & right-drag tilt
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        hoverEnabled: true
        onPressed: function(mouse) {
            root.forceActiveFocus()
            root.lastMx = mouse.x
            root.lastMy = mouse.y
            if (mouse.button === Qt.RightButton || (mouse.modifiers & Qt.ShiftModifier)) {
                root.tilting = true
            } else {
                root.dragging = true
            }
        }
        onReleased: {
            root.dragging = false
            root.tilting = false
        }
        onPositionChanged: function(mouse) {
            if (!root.dragging && !root.tilting) return
            var dx = mouse.x - root.lastMx
            var dy = mouse.y - root.lastMy
            root.lastMx = mouse.x
            root.lastMy = mouse.y
            if (root.tilting) {
                root.targetTiltDeg = Math.max(0.0, Math.min(60.0, root.targetTiltDeg - dy * 0.25))
            } else {
                // Altitude-scaled pan speed so street-level zoom feels silky & precise
                var degPerPx = Math.max(0.000025, (root.camAltKm / 14000.0) * 0.24)
                root.targetLon = ((root.targetLon - dx * degPerPx + 540.0) % 360.0) - 180.0
                root.targetLat = Math.max(-85.0, Math.min(85.0, root.targetLat + dy * degPerPx))
            }
        }
        onWheel: function(wheel) {
            var factor = wheel.angleDelta.y > 0 ? 0.76 : 1.32
            root.targetAltKm = Math.max(0.35, Math.min(24000.0, root.targetAltKm * factor))
            // Auto-tilt gently into 3D perspective when zooming to street level (<2.5 km)
            if (wheel.angleDelta.y > 0 && root.targetAltKm < 2.5 && root.targetTiltDeg < 35.0) {
                root.targetTiltDeg = Math.min(42.0, (2.5 - root.targetAltKm) / 2.15 * 42.0)
            } else if (wheel.angleDelta.y < 0 && root.targetAltKm > 8.0 && root.targetTiltDeg > 0.0) {
                root.targetTiltDeg = Math.max(0.0, root.targetTiltDeg - 8.0)
            }
        }
        onClicked: function(mouse) {
            if (mouse.button === Qt.LeftButton) {
                earthCtrl.selectEntity("")
            }
        }
    }

    // Crisp 2D projected telemetry markers & labels (zero far-side bleed-through)
    Item {
        anchors.fill: parent
        z: 10

        Repeater {
            model: earthCtrl.entityModel
            delegate: Item {
                id: pinItem
                property var proj: root.projectPoint(model.px, model.py, model.pz)
                visible: proj.ok
                x: proj.x
                y: proj.y
                z: model.isSelected ? 50 : (model.layerId === "iss" ? 40 : 10)

                // Outer pulse ring for ISS / selected / large quakes
                Rectangle {
                    visible: model.isSelected || model.layerId === "iss" || (model.layerId === "quakes" && model.magnitude >= 4.5)
                    width: (model.isSelected ? 22 : 16) * model.markerScale
                    height: width
                    radius: width * 0.5
                    anchors.centerIn: parent
                    color: "transparent"
                    border.width: model.isSelected ? 2 : 1
                    border.color: model.dotColor
                    opacity: model.isSelected ? 0.95 : 0.55
                }

                // Core oriented marker glyph (plane/ship rotated to heading, cam square, internet diamond, or dot)
                Item {
                    id: dot
                    width: (model.layerId === "flights" || model.layerId === "military" || model.layerId === "vessels") ? 14 : Math.max(7, 7 * model.markerScale)
                    height: width
                    anchors.centerIn: parent

                    Text {
                        visible: model.layerId === "flights" || model.layerId === "military" || model.layerId === "vessels"
                        anchors.centerIn: parent
                        text: "▲"
                        color: model.dotColor
                        font.pixelSize: model.isSelected ? 14 : (model.layerId === "vessels" ? 10 : 11)
                        rotation: model.heading
                    }
                    Rectangle {
                        visible: model.layerId === "cameras" || model.layerId === "internet"
                        width: model.isSelected ? 10 : 8
                        height: width
                        radius: model.layerId === "cameras" ? 2 : 0
                        rotation: model.layerId === "internet" ? 45 : 0
                        anchors.centerIn: parent
                        color: model.dotColor
                        border.width: 1
                        border.color: "#0b101a"
                    }
                    Rectangle {
                        visible: model.layerId !== "flights" && model.layerId !== "military" && model.layerId !== "vessels" && model.layerId !== "cameras" && model.layerId !== "internet"
                        width: Math.max(6, 7 * model.markerScale)
                        height: width
                        radius: width * 0.5
                        anchors.centerIn: parent
                        color: model.dotColor
                        border.width: 1
                        border.color: "#0b101a"
                    }
                }

                // Crisp glass label pill for ISS, selected, hovered, or zoomed-in priority entities
                Rectangle {
                    visible: model.isSelected
                             || root.hoveredId === model.entityId
                             || model.layerId === "iss"
                             || (model.layerId === "quakes" && model.magnitude >= 4.5)
                             || (model.layerId === "weather")
                             || (root.camAltKm < 1400 && model.priority <= 2)
                    anchors.left: dot.right
                    anchors.leftMargin: 6
                    anchors.verticalCenter: dot.verticalCenter
                    height: 19
                    width: lbl.implicitWidth + 12
                    radius: 5
                    color: model.isSelected ? "#d8111927" : "#aa0b101b"
                    border.width: 1
                    border.color: model.isSelected ? model.dotColor : "#30ffffff"

                    Text {
                        id: lbl
                        anchors.centerIn: parent
                        text: model.title
                        color: "#f2f6ff"
                        font.pixelSize: 11
                        font.weight: model.isSelected || model.layerId === "iss" ? Font.DemiBold : Font.Normal
                    }
                }

                MouseArea {
                    width: 24
                    height: 24
                    anchors.centerIn: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onEntered: root.hoveredId = model.entityId
                    onExited: if (root.hoveredId === model.entityId) root.hoveredId = ""
                    onClicked: earthCtrl.selectEntity(model.entityId)
                    onDoubleClicked: {
                        earthCtrl.selectEntity(model.entityId)
                        earthCtrl.flyTo(model.lat, model.lon, model.layerId === "iss" ? 2200 : 120)
                    }
                }
            }
        }
    }

    // Keyboard shortcuts
    Keys.onPressed: function(ev) {
        if (ev.key === Qt.Key_H) {
            root.hudVisible = !root.hudVisible
            ev.accepted = true
        } else if (ev.key === Qt.Key_R) {
            earthCtrl.toggleDvrRecord()
            ev.accepted = true
        } else if (ev.key === Qt.Key_Space && earthCtrl.mode === "dvr") {
            earthCtrl.setDvrRate(Math.abs(earthCtrl.dvrRate) > 0.01 ? 0.0 : 1.0)
            ev.accepted = true
        } else if (ev.key === Qt.Key_Escape) {
            if (earthCtrl.selectedId !== "") {
                earthCtrl.selectEntity("")
                ev.accepted = true
            }
        }
    }

    // Sleek Filament Glass HUD
    RealityEarthHud {
        anchors.fill: parent
        visible: root.hudVisible
        z: 100
    }
}
