import QtQuick
import QtQuick3D
import QtQuick3D.Helpers

Node {
    id: fieldNode
    required property var owner
    required property real viewportWidth
    required property real viewportHeight

    // Source nodes: one instanced glass draw and one instanced emissive draw.
    Model {
        objectName: "sourceGlass"
        visible: (owner.sourceNodeSpecs || []).length > 0
        instancing: owner.sourceList
        source: "meshes/source_glass_mesh.mesh"
        materials: PrincipledMaterial {
            baseColor: "#0c0816"
            metalness: 0.9
            roughness: 0.15
            opacity: 0.85
            alphaMode: PrincipledMaterial.Blend
        }
    }
    Model {
        objectName: "sourceEmissive"
        visible: (owner.sourceNodeSpecs || []).length > 0
        instancing: owner.sourceList
        source: "meshes/source_emissive_mesh.mesh"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/source_node.vert"
            fragmentShader: "shaders/source_node.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            property vector3d spinAxis: Qt.vector3d(0, 1, 0)
            property real spinAngle: 0
            property real spinShear: 0
            property vector3d nodeColor: owner.linearVec("#8fd3ff")
            property real lit: 1.0
        }
    }
    Model {
        objectName: "casteBandGuides"
        visible: owner.bandGuidePositions.length > 0
        geometry: ProceduralMesh {
            primitiveMode: ProceduralMesh.Lines
            positions: owner.bandGuidePositions
            colors: owner.bandGuideColors
        }
        materials: PrincipledMaterial {
            lighting: PrincipledMaterial.NoLighting
            vertexColorsEnabled: true
        }
    }
    Model {
        objectName: "tripwirePerimeter"
        visible: false
        y: 0.02
        geometry: ProceduralMesh {
            positions: owner.ringPositions(owner.perimeterRadius, 0.06)
            normals: owner.ringNormals(owner.perimeterRadius, 0.06)
            indexes: owner.ringIndexes()
        }
        materials: PrincipledMaterial {
            baseColor: owner.perimeterColor
            lighting: PrincipledMaterial.NoLighting
        }
    }

    Model {
        objectName: "barrierShell"
        position: Qt.vector3d(
            owner.finiteNum(owner.barrierSpec.cx, 0),
            owner.finiteNum(owner.barrierSpec.cy, 0.5),
            owner.finiteNum(owner.barrierSpec.cz, 0)
        )
        // #Sphere, like #Cylinder, is a 100-unit primitive: diameter 100,
        // radius 50. scale (R/50) makes a world radius of R metres.
        // Using R/100 made a 16 m oval that sat inside the 32 m gates.
        scale: Qt.vector3d(owner.finiteNum(owner.barrierSpec.a, 38) / 50.0,
                           owner.finiteNum(owner.barrierSpec.h, 13) / 50.0,
                           owner.finiteNum(owner.barrierSpec.a, 38) / 50.0)
        source: "#Sphere"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/barrier.vert"
            fragmentShader: "shaders/barrier.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            cullMode: Material.NoCulling
            property vector3d barrierColor: Qt.vector3d(0.486, 0.424, 0.949)
            property real rimPow: 4.0
            // Dark field, lit grid. body 0, a low back fill, cell slightly
            // quieter than the previous lit-dome look. In coreFocus the
            // whole barrier fades to 0.25 of these gains over the ease.
            property real barrierFade: 1.0 - 0.75 * owner.coreToneU
            property real rimGain: 0.12 * barrierFade
            property real cell: 2.2
            property real lineW: 0.045
            property real cellGain: 0.040 * barrierFade
            property real body: 0.0
            property real backGain: 0.05 * barrierFade
            property real emp: owner.egressMuted ? 1.0 : 0.0
            property real gateCount: Math.min(8, (owner.gateList || []).length)
            property vector4d gate0: owner._gateV(0)
            property vector4d gate1: owner._gateV(1)
            property vector4d gate2: owner._gateV(2)
            property vector4d gate3: owner._gateV(3)
            property vector4d gate4: owner._gateV(4)
            property vector4d gate5: owner._gateV(5)
            property vector4d gate6: owner._gateV(6)
            property vector4d gate7: owner._gateV(7)
            property vector4d gateCol0: owner._gateC(0)
            property vector4d gateCol1: owner._gateC(1)
            property vector4d gateCol2: owner._gateC(2)
            property vector4d gateCol3: owner._gateC(3)
            property vector4d gateCol4: owner._gateC(4)
            property vector4d gateCol5: owner._gateC(5)
            property vector4d gateCol6: owner._gateC(6)
            property vector4d gateCol7: owner._gateC(7)
        }
    }

    Model {
        objectName: "gateFrames"
        visible: (owner.gateList || []).length > 0 && owner.coreToneU < 0.85
        opacity: 1.0 - owner.coreToneU
        instancing: owner.gateFrameList
        geometry: ProceduralMesh {
            positions: owner.gateFramePositions
            indexes: owner.gateFrameIndexes
        }
        materials: PrincipledMaterial {
            baseColor: "#5a5d63"
            metalness: 0.55
            roughness: 0.38
            lighting: PrincipledMaterial.NoLighting
        }
    }
    Model {
        objectName: "gateBlades"
        visible: owner.gateBladeList.instances.length > 0 && owner.coreToneU < 0.85
        opacity: 1.0 - owner.coreToneU
        instancing: owner.gateBladeList
        geometry: ProceduralMesh {
            positions: owner.gateBladePositions
            indexes: owner.gateBladeIndexes
        }
        materials: PrincipledMaterial {
            baseColor: "#6a6e76"
            metalness: 0.55
            roughness: 0.40
            lighting: PrincipledMaterial.NoLighting
        }
    }
    Model {
        objectName: "gatePortals"
        visible: owner.gatePortalList.instances.length > 0 && owner.coreToneU < 0.85
        opacity: 1.0 - owner.coreToneU
        instancing: owner.gatePortalList
        geometry: ProceduralMesh {
            positions: owner.gatePortalPositions
            indexes: owner.gatePortalIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/gate_emit.vert"
            fragmentShader: "shaders/gate_emit.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            property real gain: 0.35
            property real waveK: 18.0
            property real wavePh: 0.0
        }
    }
    Model {
        objectName: "gateLocks"
        visible: owner.gateLockList.instances.length > 0 && owner.coreToneU < 0.85
        opacity: 1.0 - owner.coreToneU
        instancing: owner.gateLockList
        geometry: ProceduralMesh {
            positions: owner.gateLockPositions
            indexes: owner.gateLockIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/gate_emit.vert"
            fragmentShader: "shaders/gate_emit.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            property real gain: 0.35
            property real waveK: 0.0
            property real wavePh: 0.0
        }
    }
    Model {
        objectName: "harvestLinkGlow"
        visible: (owner.harvestLinks || []).length > 0
        geometry: ProceduralMesh {
            positions: owner.linkGlowPositions
            indexes: owner.linkGlowIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/link_emit.vert"
            fragmentShader: "shaders/link_emit.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            // Faint 0.35 alpha glow at 3x width; harvester caste colour.
            property vector3d linkColor: Qt.vector3d(0.561, 0.827, 1.0)
            property real gain: 0.18
        }
    }
    Model {
        objectName: "harvestLinks"
        visible: (owner.harvestLinks || []).length > 0
        geometry: ProceduralMesh {
            positions: owner.linkPositions
            indexes: owner.linkIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/link_emit.vert"
            fragmentShader: "shaders/link_emit.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
            // >= 2.0 px, alpha 0.6, harvester caste colour #8fd3ff.
            property vector3d linkColor: Qt.vector3d(0.561, 0.827, 1.0)
            property real gain: 0.60
        }
    }
    Model {
        objectName: "toolSparksWorld"
        visible: owner.toolsCount > 0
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
            property real gain: 0.75
            property vector3d litArc: Qt.vector3d(0, 0, 2)
            property real dim: 1
            property real backGain: owner.ringBackGain
            property vector3d orbCentre: owner.orbCentre
        }
    }
    Model {
        objectName: "eyeGlints"
        visible: !owner.coreMode && owner.memoryBeadList.instances.length > 0
        instancing: owner.memoryBeadList
        source: "meshes/orb_bead_mesh.mesh"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/eye_glint.vert"
            fragmentShader: "shaders/eye_glint.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            depthDrawMode: Material.NeverDepthDraw
        }
    }

    Model {
        objectName: "dataConduitCloud"
        source: "#Sphere"
        visible: (owner.liveCounts["__conduits"] || 0) > 0
        instancing: owner.conduitList
        materials: PrincipledMaterial {
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#ffffff"
            emissiveFactor: Qt.vector3d(0.95, 0.95, 1.0)
        }
    }

    Model {
        objectName: "glyphTrails"
        source: "#Rectangle"
        visible: owner.glyphCount > 0
        instancing: owner.glyphList
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/glyph.vert"
            fragmentShader: "shaders/glyph.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            cullMode: Material.NoCulling
            depthDrawMode: Material.NeverDepthDraw
            property real uTime: owner.sceneTime
            property TextureInput uAtlas: TextureInput {
                texture: Texture {
                    // ASCII 32..127 in a 16 x 6 grid, white on clear; the shader tints it.
                    sourceItem: Item {
                        width: 1024
                        height: 384
                        Repeater {
                            model: 96
                            Text {
                                required property int index
                                x: (index % 16) * 64
                                y: Math.floor(index / 16) * 64
                                width: 64
                                height: 64
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                font.family: owner.glyphFontFamily
                                font.pixelSize: 44
                                color: Qt.rgba(1, 1, 1, 1)
                                text: String.fromCharCode(32 + index)
                            }
                        }
                    }
                }
            }
        }
    }

    Model {
        objectName: "entryParticleCloud"
        source: "#Sphere"
        // #Sphere is 100 units; this model scale keeps a leaked
        // instance scale of 1 at 0.12 m instead of 100 m.
        scale: Qt.vector3d(0.0012, 0.0012, 0.0012)
        visible: (owner.liveCounts["__particles"] || 0) > 0
        instancing: owner.particleList
        materials: PrincipledMaterial {
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#d9ccff"
            emissiveFactor: Qt.vector3d(0.85, 0.82, 1.0)
        }
    }

    // Starfield: 3 parallax layers, 1,000 points, one ProceduralMesh draw.
    // The vertex shader turns each layer about the hive axis at its rate.
    Model {
        objectName: "starLayers"
        visible: owner.starPositions.length > 0
        geometry: ProceduralMesh {
            primitiveMode: ProceduralMesh.Triangles
            positions: owner.starPositions
            colors: owner.starColors
            uv0s: owner.starUv0s
            uv1s: owner.starUv1s
            indexes: owner.starIndexes
        }
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/star.vert"
            fragmentShader: "shaders/star.frag"
            sourceBlend: CustomMaterial.One
            destinationBlend: CustomMaterial.One
            cullMode: Material.NoCulling
            depthDrawMode: Material.NeverDepthDraw
            property real uViewportW: Math.max(1, fieldNode.viewportWidth)
            property real uViewportH: Math.max(1, fieldNode.viewportHeight)
            property real uStarDrift: owner.starDrift
        }
    }
}
