import QtQuick
import QtQuick3D
import QtQuick3D.Helpers

Node {
    id: hiveCore
    objectName: "hiveCore"
    y: 1.6
    required property var owner
    required property real viewportHeight

    Node {
        objectName: "orbBody"
        Model {
            id: orbCore
            objectName: "orbCore"
            source: "meshes/orb_core_mesh.mesh"
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                vertexShader: "shaders/orb_shell.vert"
                fragmentShader: "shaders/orb_core.frag"
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                property real coreGain: owner.orbCoreGain
                property real coreFloor: owner.orbCoreFloor
                property real energy: owner.orbEnergyShown
                property real coreSoftPow: owner.orbCoreSoftPow
                property real coreTightPow: owner.orbCoreTightPow
                property real coreTightMix: owner.orbCoreTightMix
                property vector3d coreCentre: owner.linearVec("#f3edff")
                property vector3d coreEdge: owner.linearVec("#b48cf5")
            }
        }
        Model {
            objectName: "orbFilaments"
            source: "meshes/orb_filaments_d_mesh.mesh"
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                vertexShader: "shaders/emission_minpx.vert"
                fragmentShader: "shaders/orb_emission.frag"
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                property vector3d spinAxis: Qt.vector3d(0.25, 1.0, 0.2)
                property real spinAngle: owner.orbSpinAngle
                property real spinShear: 0.15
                property vector3d tint: Qt.vector3d(1, 1, 1)
                property real gain: owner.orbFilamentGain * owner.orbEnergyShown
                property vector3d litArc: Qt.vector3d(0, 0, 2)
                property real dim: 1
                property real tubeRadius: owner.filTube
                property real minPx: owner.filMinPx
                property real pxAngle: 0.6306 / Math.max(1, hiveCore.viewportHeight)
                property real backGain: 1.0
                property vector3d orbCentre: owner.orbCentre
            }
        }
        Model {
            objectName: "orbShell"
            source: "meshes/orb_shell_mesh.mesh"
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                vertexShader: "shaders/orb_shell.vert"
                fragmentShader: "shaders/orb_shell.frag"
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                cullMode: Material.NoCulling
                property vector3d shellColor: owner.linearVec("#b4a0f2")
                property real energy: owner.orbEnergyShown
                property real shellPower: owner.orbShellPower
                property real shellGain: owner.orbShellGain
                property real shellBody: owner.orbShellBody
                property vector4d impact: owner.orbImpact
            }
        }
        Model {
            objectName: "orbPulseShell"
            source: "meshes/orb_shell_mesh.mesh"
            visible: owner.pulseGain > 0.01
            scale: Qt.vector3d(owner.pulseScale, owner.pulseScale, owner.pulseScale)
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                vertexShader: "shaders/orb_shell.vert"
                fragmentShader: "shaders/orb_shell.frag"
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                cullMode: Material.NoCulling
                property vector3d shellColor: owner.linearVec("#b4a0f2")
                property real energy: owner.pulseGain
                property real shellPower: owner.orbShellPower
                property real shellGain: owner.orbPulseShellGain
                property real shellBody: 0
                property vector4d impact: Qt.vector4d(0, 1, 0, -1)
            }
        }
    }
    Node {
        id: memoryTilt
        objectName: "memoryTilt"
        eulerRotation: Qt.vector3d(6.62, 0, -28.75)
        Node {
            id: memorySpinNode
            objectName: "memorySpinNode"
            eulerRotation.y: owner.memorySpin
            Model {
                objectName: "orbRingMemory"
                visible: false
                source: "meshes/orb_ring_memory_d_mesh.mesh"
                materials: CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/emission_minpx.vert"
                    fragmentShader: "shaders/orb_emission.frag"
                    sourceBlend: CustomMaterial.One
                    destinationBlend: CustomMaterial.One
                    depthDrawMode: Material.NeverDepthDraw
                    property vector3d spinAxis: Qt.vector3d(0, 1, 0)
                    property real spinAngle: 0
                    property real spinShear: 0
                    property vector3d tint: Qt.vector3d(1, 1, 1)
                    property real gain: 0.95
                    property vector3d litArc: Qt.vector3d(0, 0, 2)
                    property real dim: 1
                    property real tubeRadius: 0.016
                    property real minPx: owner.ringMinPx
                    property real pxAngle: 0.6306 / Math.max(1, hiveCore.viewportHeight)
                    property real backGain: owner.ringBackGain
                    property vector3d orbCentre: owner.orbCentre
                }
            }
            Model {
                objectName: "orbMemoryBeads"
                visible: false
                instancing: owner.memoryBeadList
                source: "meshes/orb_bead_mesh.mesh"
                materials: CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/orb_bead.vert"
                    fragmentShader: "shaders/orb_emission.frag"
                    sourceBlend: CustomMaterial.One
                    destinationBlend: CustomMaterial.One
                    depthDrawMode: Material.NeverDepthDraw
                    property vector3d spinAxis: Qt.vector3d(0, 1, 0)
                    property real spinAngle: 0
                    property real spinShear: 0
                    property vector3d tint: Qt.vector3d(1, 1, 1)
                    property real gain: 1.6
                    property vector3d litArc: Qt.vector3d(0, 0, 2)
                    property real dim: 1
                    property real backGain: owner.ringBackGain
                    property vector3d orbCentre: owner.orbCentre
                }
            }
        }
    }
    Node {
        id: toolsTilt
        objectName: "toolsTilt"
        eulerRotation: Qt.vector3d(-0.22, 0, 13.97)
        Node {
            id: toolsSpinNode
            objectName: "toolsSpinNode"
            eulerRotation.y: owner.toolsSpin
            Model {
                objectName: "orbRingTools"
                visible: false
                source: "meshes/orb_ring_tools_d_mesh.mesh"
                materials: CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/emission_minpx.vert"
                    fragmentShader: "shaders/orb_emission.frag"
                    sourceBlend: CustomMaterial.One
                    destinationBlend: CustomMaterial.One
                    depthDrawMode: Material.NeverDepthDraw
                    property vector3d spinAxis: Qt.vector3d(0, 1, 0)
                    property real spinAngle: 0
                    property real spinShear: 0
                    property vector3d tint: Qt.vector3d(1, 1, 1)
                    property real gain: 0.85
                    property vector3d litArc: owner.toolsLitArc
                    property real dim: 1
                    property real tubeRadius: 0.020
                    property real minPx: owner.ringMinPx
                    property real pxAngle: 0.6306 / Math.max(1, hiveCore.viewportHeight)
                    property real backGain: owner.ringBackGain
                    property vector3d orbCentre: owner.orbCentre
                }
            }
            Model {
                objectName: "orbToolBeads"
                visible: false
                instancing: owner.toolBeadList
                source: "meshes/orb_bead_mesh.mesh"
                materials: CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/orb_bead.vert"
                    fragmentShader: "shaders/orb_emission.frag"
                    sourceBlend: CustomMaterial.One
                    destinationBlend: CustomMaterial.One
                    depthDrawMode: Material.NeverDepthDraw
                    property vector3d spinAxis: Qt.vector3d(0, 1, 0)
                    property real spinAngle: 0
                    property real spinShear: 0
                    property vector3d tint: Qt.vector3d(1, 1, 1)
                    property real gain: 2.8
                    property vector3d litArc: Qt.vector3d(0, 0, 2)
                    property real dim: 1
                    property real backGain: owner.ringBackGain
                    property vector3d orbCentre: owner.orbCentre
                }
            }
        }
    }
    Node {
        id: resultsTilt
        objectName: "resultsTilt"
        eulerRotation: Qt.vector3d(-4.52, 0, 2.86)
        visible: owner.resultsFade > 0.001
        scale: Qt.vector3d(owner.resultsRadius / owner.resultsRingAuthored,
                           owner.resultsRadius / owner.resultsRingAuthored,
                           owner.resultsRadius / owner.resultsRingAuthored)
        Model {
            objectName: "orbRingResults"
            visible: false
            source: "meshes/orb_ring_results_d_mesh.mesh"
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                vertexShader: "shaders/emission_minpx.vert"
                fragmentShader: "shaders/orb_emission.frag"
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.One
                depthDrawMode: Material.NeverDepthDraw
                property vector3d spinAxis: Qt.vector3d(0, 1, 0)
                property real spinAngle: 0
                property real spinShear: 0
                property vector3d tint: Qt.vector3d(1, 1, 1)
                property real gain: 0.42 * owner.resultsFade
                property vector3d litArc: Qt.vector3d(0, 0, 2)
                property real dim: 1
                property real tubeRadius: 0.011
                property real minPx: owner.ringMinPx
                property real pxAngle: 0.6306 / Math.max(1, hiveCore.viewportHeight)
                property real backGain: owner.ringBackGain
                property vector3d orbCentre: owner.orbCentre
            }
        }
    }
    Model {
        objectName: "orbOrnaments"
        visible: owner.orbOrnamentPositions.length > 0
        geometry: ProceduralMesh {
            primitiveMode: ProceduralMesh.Triangles
            positions: owner.orbOrnamentPositions
            normals: owner.orbOrnamentNormals
            colors: owner.orbOrnamentColors
            uv0s: owner.orbOrnamentUvs
            indexes: owner.orbOrnamentIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/orb_ornament.vert"
            fragmentShader: "shaders/orb_ornament.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            property vector3d memoryTiltEuler: owner.memoryTiltEuler()
            property vector3d toolsTiltEuler: owner.toolsTiltEuler()
            property vector3d resultsTiltEuler: owner.resultsTiltEuler()
            property real memorySpin: owner.memorySpin
            property real toolsSpin: owner.toolsSpin
            property real resultsScale: owner.resultsRadius / owner.resultsRingAuthored
            property real resultsFade: owner.resultsFade
            property real memoryBeadRadius: owner.memoryBeadRadius
            property real toolsBeadRadius: owner.toolsBeadRadius
            property real ringMinPx: owner.ringMinPx
            property real pxAngle: 0.6306 / Math.max(1, hiveCore.viewportHeight)
            property real backGain: owner.ringBackGain
            property vector3d orbCentre: owner.orbCentre
            property vector3d tint: Qt.vector3d(1, 1, 1)
            property real gain: 1
            property vector3d litArc: owner.toolsLitArc
            property real dim: 1
        }
    }
}
