import QtQuick
import QtQuick3D
import Arelis.Reality 1.0

Item {
    id: root
    objectName: "RealitySolarView"
    focus: true

    property real camYaw: 34.0
    property real camPitch: 28.0
    property real targetYaw: 34.0
    property real targetPitch: 28.0
    property real camDistM: solarCtrl ? solarCtrl.camDistM : 4.188e12
    property real targetDistM: camDistM
    property real shaderTime: 0.0
    property int fpsFrames: 0
    property real fpsAccum: 0.0

    function colorToVec3(hexStr) {
        const c = Qt.color(hexStr || "#88aaff")
        return Qt.vector3d(c.r, c.g, c.b)
    }

    // Exact camera-basis projection for crisp 60 FPS 2D body labels
    function projectPoint(wx, wy, wz) {
        const yaw = root.camYaw * Math.PI / 180.0
        const pitch = root.camPitch * Math.PI / 180.0
        const cy = Math.cos(yaw), sy = Math.sin(yaw)
        const cp = Math.cos(pitch), sp = Math.sin(pitch)
        // Camera at (60*cp*sy, 60*sp, 60*cp*cy) looking at origin (0,0,0)
        const cx = 60.0 * cp * sy
        const cpy = 60.0 * sp
        const cz = 60.0 * cp * cy
        // Forward F = -camDir, Right R = (cy, 0, -sy), Up U = (-sp*sy, cp, -sp*cy)
        const dx = wx - cx
        const dy = wy - cpy
        const dz = wz - cz
        const fwd = -(dx * cp * sy + dy * sp + dz * cp * cy)
        if (fwd <= 0.1)
            return { ok: false, x: -999, y: -999 }
        const rx = dx * cy - dz * sy
        const ry = -dx * sp * sy + dy * cp - dz * sp * cy
        const halfH = Math.tan(22.5 * Math.PI / 180.0)
        const w = Math.max(1, view3d.width)
        const h = Math.max(1, view3d.height)
        const aspect = w / h
        const ndcX = rx / (fwd * halfH * aspect)
        const ndcY = ry / (fwd * halfH)
        return {
            ok: true,
            x: (ndcX * 0.5 + 0.5) * w,
            y: (0.5 - ndcY * 0.5) * h
        }
    }

    Connections {
        target: solarCtrl
        function onCameraFlyRequested(distM, yawDeg, pitchDeg) {
            root.targetDistM = distM
            root.targetYaw = yawDeg
            root.targetPitch = pitchDeg
        }
    }

    FrameAnimation {
        running: root.visible
        onTriggered: {
            const dt = Math.min(0.05, Math.max(0.001, frameTime))
            root.shaderTime += dt
            root.fpsFrames += 1
            root.fpsAccum += frameTime
            if (root.fpsAccum >= 0.75) {
                if (solarCtrl)
                    solarCtrl.reportFps(Math.round(root.fpsFrames / root.fpsAccum))
                root.fpsFrames = 0
                root.fpsAccum = 0.0
            }

            // Smooth exponential camera easing (SpaceEngine / Stellarium feel)
            const k = 1.0 - Math.exp(-dt * 9.5)
            root.camYaw += (root.targetYaw - root.camYaw) * k
            root.camPitch += (root.targetPitch - root.camPitch) * k
            const logCur = Math.log(Math.max(root.camDistM, 1000.0))
            const logTgt = Math.log(Math.max(root.targetDistM, 1000.0))
            const nextDist = Math.exp(logCur + (logTgt - logCur) * k)
            if (Math.abs(nextDist - root.camDistM) / Math.max(root.camDistM, 1.0) > 1e-4
                || Math.abs(root.targetYaw - root.camYaw) > 0.02
                || Math.abs(root.targetPitch - root.camPitch) > 0.02) {
                root.camDistM = nextDist
                if (solarCtrl)
                    solarCtrl.syncCamera(root.camDistM, root.camYaw, root.camPitch)
            }
        }
    }

    Keys.onPressed: function (event) {
        if (!solarCtrl)
            return
        if (event.key === Qt.Key_Space) {
            solarCtrl.togglePlay()
            event.accepted = true
        } else if (event.key === Qt.Key_L) {
            solarCtrl.snapNow()
            event.accepted = true
        } else if (event.key === Qt.Key_F) {
            solarCtrl.frameOverview()
            event.accepted = true
        } else if (event.key === Qt.Key_R) {
            solarCtrl.reverseDirection()
            event.accepted = true
        } else if (event.key === Qt.Key_BracketLeft) {
            solarCtrl.nudgeRate(-1)
            event.accepted = true
        } else if (event.key === Qt.Key_BracketRight) {
            solarCtrl.nudgeRate(1)
            event.accepted = true
        } else if (event.key === Qt.Key_E) {
            solarCtrl.requestEnterEarth()
            event.accepted = true
        } else if (event.key === Qt.Key_Escape) {
            solarCtrl.requestClose()
            event.accepted = true
        } else if (event.key >= Qt.Key_1 && event.key <= Qt.Key_9) {
            const names = ["Sun", "Mercury", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]
            const idx = event.key - Qt.Key_1
            if (idx >= 0 && idx < names.length) {
                solarCtrl.flyToBody(names[idx])
                event.accepted = true
            }
        }
    }

    View3D {
        id: view3d
        anchors.fill: parent

        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Color
            clearColor: "#04030a"
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: SceneEnvironment.High
            tonemapMode: SceneEnvironment.TonemapModeACES
        }

        // Camera orbits at constant 60 scene units around floating origin (focus body)
        Node {
            id: cameraRig
            eulerRotation: Qt.vector3d(-root.camPitch, root.camYaw, 0)
            PerspectiveCamera {
                id: mainCamera
                position: Qt.vector3d(0, 0, 60)
                fieldOfView: 45
                clipNear: 0.05
                clipFar: 250000
            }
        }

        // Deep-space Milky Way backdrop sphere aligned to exact J2000 Galactic coordinates
        Model {
            id: milkyWayDome
            source: "#Sphere"
            scale: Qt.vector3d(1600, 1600, 1600)
            rotation: solarCtrl ? solarCtrl.milkyWayQuat : Qt.quaternion(1, 0, 0, 0)
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                cullMode: Material.FrontFaceCulling
                depthDrawMode: Material.NeverDepthDraw
                vertexShader: "shaders/body.vert"
                fragmentShader: "shaders/sky.frag"
                property real uGain: 0.34
                property TextureInput uSkyTex: TextureInput {
                    texture: Texture {
                        source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.MilkyWay) ? solarCtrl.texUrls.MilkyWay : ""
                        generateMipmaps: true
                        mipFilter: Texture.Linear
                    }
                }
            }
        }

        // Real Hipparcos + Galactic plane colored starfield
        Model {
            id: starfieldModel
            geometry: StarfieldGeometry {
                id: starfieldGeom
            }
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                cullMode: Material.NoCulling
                vertexShader: "shaders/star.vert"
                fragmentShader: "shaders/star.frag"
                property real uViewportW: Math.max(1, view3d.width)
                property real uViewportH: Math.max(1, view3d.height)
            }
        }

        // Optional subtle polar ecliptic AU grid
        Model {
            id: eclipticGridModel
            visible: solarCtrl ? solarCtrl.showGrid : false
            geometry: EclipticGridGeometry {
                id: eclipticGridGeom
                objectName: "eclipticGridGeom"
            }
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                depthDrawMode: Material.NeverDepthDraw
                cullMode: Material.NoCulling
                vertexShader: "shaders/line.vert"
                fragmentShader: "shaders/line.frag"
            }
        }

        // Orbital ellipses & sandbox trails (single GPU draw call)
        Model {
            id: orbitCurvesModel
            visible: solarCtrl ? solarCtrl.showOrbits : true
            geometry: OrbitCurvesGeometry {
                id: orbitCurvesGeom
                objectName: "orbitCurvesGeom"
            }
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                sourceBlend: CustomMaterial.SrcAlpha
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                depthDrawMode: Material.NeverDepthDraw
                cullMode: Material.NoCulling
                vertexShader: "shaders/line.vert"
                fragmentShader: "shaders/line.frag"
            }
        }

        // Dynamic Solar System bodies (persistent QAbstractListModel -> 60 FPS zero-recreate)
        Repeater3D {
            model: solarCtrl ? solarCtrl.bodyModel : null
            delegate: Node {
                id: bodyNode
                required property string bodyName
                required property string kind
                required property real px
                required property real py
                required property real pz
                required property real radiusUnits
                required property real sphereScale
                required property string bodyColor
                required property string atmoColor
                required property real atmoStrength
                required property real tiltDeg
                required property real spinDeg
                required property real rotW
                required property real rotX
                required property real rotY
                required property real rotZ
                required property string texUrl
                required property bool shown
                required property bool isSun
                required property bool isEarth
                required property bool isSaturn
                required property bool isMoon
                visible: bodyNode.shown
                position: Qt.vector3d(bodyNode.px, bodyNode.py, bodyNode.pz)

                // Sun / Star mesh + volumetric corona
                Model {
                    visible: bodyNode.isSun
                    source: "#Sphere"
                    scale: Qt.vector3d(bodyNode.sphereScale, bodyNode.sphereScale, bodyNode.sphereScale)
                    eulerRotation: Qt.vector3d(0, bodyNode.spinDeg, 0)
                    materials: CustomMaterial {
                        shadingMode: CustomMaterial.Unshaded
                        vertexShader: "shaders/body.vert"
                        fragmentShader: "shaders/sun.frag"
                        property real uTime: root.shaderTime
                        property real uGain: 1.28
                        property TextureInput uSunTex: TextureInput {
                            texture: Texture {
                                source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.Sun) ? solarCtrl.texUrls.Sun : ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                    }
                }

                Model {
                    visible: bodyNode.isSun
                    source: "#Sphere"
                    scale: Qt.vector3d(
                        bodyNode.sphereScale * 2.55,
                        bodyNode.sphereScale * 2.55,
                        bodyNode.sphereScale * 2.55
                    )
                    materials: CustomMaterial {
                        shadingMode: CustomMaterial.Unshaded
                        sourceBlend: CustomMaterial.One
                        destinationBlend: CustomMaterial.One
                        depthDrawMode: Material.NeverDepthDraw
                        vertexShader: "shaders/body.vert"
                        fragmentShader: "shaders/corona.frag"
                        property real uGain: 0.95
                    }
                }

                // Earth with exact GMST + obliquity quaternion, city lights, clouds, Rayleigh rim, solar eclipse
                Model {
                    visible: bodyNode.isEarth
                    source: "#Sphere"
                    scale: Qt.vector3d(bodyNode.sphereScale, bodyNode.sphereScale, bodyNode.sphereScale)
                    rotation: Qt.quaternion(bodyNode.rotW, bodyNode.rotX, bodyNode.rotY, bodyNode.rotZ)
                    materials: CustomMaterial {
                        shadingMode: CustomMaterial.Unshaded
                        vertexShader: "shaders/body.vert"
                        fragmentShader: "shaders/earth.frag"
                        property vector3d uSunPos: solarCtrl ? solarCtrl.sunScenePos : Qt.vector3d(0, 0, 0)
                        property vector3d uOccPos: solarCtrl ? solarCtrl.moonScenePos : Qt.vector3d(0, 0, 0)
                        property real uOccRadius: solarCtrl ? solarCtrl.moonDisplayRadius : 0.0
                        property real uTime: root.shaderTime
                        property TextureInput uDayTex: TextureInput {
                            texture: Texture {
                                source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.Earth) ? solarCtrl.texUrls.Earth : ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                        property TextureInput uNightTex: TextureInput {
                            texture: Texture {
                                source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.Earth_night) ? solarCtrl.texUrls.Earth_night : ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                        property TextureInput uCloudTex: TextureInput {
                            texture: Texture {
                                source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.Earth_clouds) ? solarCtrl.texUrls.Earth_clouds : ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                    }
                }

                // Standard planets, moons, dwarfs, asteroids, comets (exact 3D IAU quaternion + ring/eclipse shadows)
                Model {
                    visible: !bodyNode.isSun && !bodyNode.isEarth
                    source: "#Sphere"
                    scale: Qt.vector3d(bodyNode.sphereScale, bodyNode.sphereScale, bodyNode.sphereScale)
                    rotation: Qt.quaternion(bodyNode.rotW, bodyNode.rotX, bodyNode.rotY, bodyNode.rotZ)
                    materials: CustomMaterial {
                        shadingMode: CustomMaterial.Unshaded
                        vertexShader: "shaders/body.vert"
                        fragmentShader: "shaders/planet.frag"
                        property vector3d uSunPos: solarCtrl ? solarCtrl.sunScenePos : Qt.vector3d(0, 0, 0)
                        property vector3d uAtmoColor: root.colorToVec3(bodyNode.atmoColor)
                        property real uAtmoStrength: bodyNode.atmoStrength
                        property real uHasRingShadow: bodyNode.isSaturn ? 1.0 : 0.0
                        property vector3d uRingNormal: solarCtrl ? solarCtrl.saturnRingNormal : Qt.vector3d(0, 1, 0)
                        property vector3d uPlanetPos: solarCtrl ? solarCtrl.saturnScenePos : Qt.vector3d(0, 0, 0)
                        property real uPlanetRadius: solarCtrl ? solarCtrl.saturnDisplayRadius : 1.0
                        property vector3d uOccPos: solarCtrl ? solarCtrl.earthScenePos : Qt.vector3d(0, 0, 0)
                        property real uOccRadius: (bodyNode.isMoon && solarCtrl) ? solarCtrl.earthDisplayRadius : 0.0
                        property TextureInput uTex: TextureInput {
                            texture: Texture {
                                source: bodyNode.texUrl || ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                    }
                }

                // Saturn's translucent rings aligned to exact 3D IAU pole + Cassini Division + analytic shadow
                Model {
                    visible: bodyNode.isSaturn
                    scale: Qt.vector3d(bodyNode.radiusUnits, bodyNode.radiusUnits, bodyNode.radiusUnits)
                    rotation: solarCtrl ? solarCtrl.saturnRingQuat : Qt.quaternion(1, 0, 0, 0)
                    geometry: SaturnRingGeometry {}
                    materials: CustomMaterial {
                        shadingMode: CustomMaterial.Unshaded
                        sourceBlend: CustomMaterial.SrcAlpha
                        destinationBlend: CustomMaterial.OneMinusSrcAlpha
                        cullMode: Material.NoCulling
                        vertexShader: "shaders/body.vert"
                        fragmentShader: "shaders/saturn_ring.frag"
                        property vector3d uSunPos: solarCtrl ? solarCtrl.sunScenePos : Qt.vector3d(0, 0, 0)
                        property vector3d uPlanetPos: solarCtrl ? solarCtrl.saturnScenePos : Qt.vector3d(0, 0, 0)
                        property real uPlanetRadius: solarCtrl ? solarCtrl.saturnDisplayRadius : 1.0
                        property TextureInput uRingTex: TextureInput {
                            texture: Texture {
                                source: (solarCtrl && solarCtrl.texUrls && solarCtrl.texUrls.Saturn_ring) ? solarCtrl.texUrls.Saturn_ring : ""
                                generateMipmaps: true
                                mipFilter: Texture.Linear
                            }
                        }
                    }
                }
            }
        }
    }

    // Orbit drag + logarithmic scroll zoom (below HUD panels so HUD eats its own clicks)
    MouseArea {
        id: cameraMouse
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        property real lastX: 0
        property real lastY: 0

        onPressed: function (mouse) {
            root.forceActiveFocus()
            lastX = mouse.x
            lastY = mouse.y
        }
        onPositionChanged: function (mouse) {
            if (!pressed)
                return
            const dx = mouse.x - lastX
            const dy = mouse.y - lastY
            lastX = mouse.x
            lastY = mouse.y
            root.targetYaw -= dx * 0.28
            root.targetPitch = Math.max(-85.0, Math.min(85.0, root.targetPitch + dy * 0.24))
        }
        onWheel: function (wheel) {
            const notches = wheel.angleDelta.y / 120.0
            const factor = Math.pow(0.82, notches)
            root.targetDistM = Math.max(50000.0, Math.min(140.0 * 149597870700.0, root.targetDistM * factor))
        }
    }

    // Crisp projected 2D body labels (click = select, double-click = fly to)
    Item {
        id: labelsLayer
        anchors.fill: parent
        visible: solarCtrl ? solarCtrl.showLabels : true

        Repeater {
            model: solarCtrl ? solarCtrl.bodyModel : null
            delegate: Item {
                id: lblItem
                required property string bodyName
                required property string bodyColor
                required property real px
                required property real py
                required property real pz
                required property bool shown
                required property bool selected
                required property bool focused
                property var proj: root.projectPoint(lblItem.px, lblItem.py, lblItem.pz)
                property bool inFront: !!proj.ok
                property bool inBounds: proj.x > 256 && proj.x < labelsLayer.width - 314 && proj.y > 64 && proj.y < labelsLayer.height - 68
                visible: lblItem.shown && inFront && inBounds && (!lblItem.focused || root.camDistM > 3.0e10)
                x: proj.x
                y: proj.y

                Row {
                    x: 8
                    y: -9
                    spacing: 5
                    Rectangle {
                        width: 6
                        height: 6
                        radius: 3
                        anchors.verticalCenter: parent.verticalCenter
                        color: lblItem.bodyColor
                        opacity: lblItem.selected ? 1.0 : 0.78
                    }
                    Text {
                        text: lblItem.bodyName
                        font.pixelSize: lblItem.selected ? 12 : 11
                        font.weight: lblItem.selected ? Font.DemiBold : Font.Normal
                        color: lblItem.selected ? "#f5f0ff" : "#cbd5e1"
                        style: Text.Outline
                        styleColor: "#cc04030a"
                    }
                }

                MouseArea {
                    x: -10
                    y: -14
                    width: 96
                    height: 28
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (solarCtrl)
                            solarCtrl.selectBody(lblItem.bodyName)
                    }
                    onDoubleClicked: {
                        if (solarCtrl)
                            solarCtrl.flyToBody(lblItem.bodyName)
                    }
                }
            }
        }
    }

    // Cohesive Filament Glass HUD
    RealityHud {
        id: hud
        anchors.fill: parent
    }
}
