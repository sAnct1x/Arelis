import QtQuick
import QtQuick3D
import Arelis.Overseer

Node {
    id: swarmNode
    required property var owner
    required property real viewportHeight
    property alias unitTexData: unitTexData
    property alias strandTexData: strandTexData

    OverseerUnitTex { id: unitTexData; objectName: "overseerUnitTex" }
    OverseerStrandTex { id: strandTexData; objectName: "overseerStrandTex" }

    Repeater3D {
        id: instancedSwarm
        objectName: "instancedSwarm"
        model: owner.descriptors
        Model {
            required property var modelData
            objectName: "instanced-" + modelData.key
            source: modelData.source
            // Per-caste models stay in the tree for tests; drawing
            // goes through mergedSwarm (one draw per lod).
            visible: false
            instancing: owner.lists[modelData.key]
            materials: [
                CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/sentinel_head.vert"
                    fragmentShader: "shaders/sentinel_head.frag"
                    property real eyeGain: modelData.lod === 0 ? 1.35 : 1.15
                    property real rimGain: modelData.lod === 0 ? 0.020 : (modelData.lod === 1 ? 0.030 : 0.060)
                    property real seamGain: modelData.lod === 0 ? 0.45 : (modelData.lod === 1 ? 0.50 : 1.00)
                    property real hullMetal: 0.55
                    property real hullRough: 0.38
                    property vector3d ambSky: Qt.vector3d(0.1000, 0.1050, 0.1300)
                    property vector3d ambGround: Qt.vector3d(0.0300, 0.0300, 0.0350)
                    property real edgeGain: 1.20
                    property real eyeMinPx: modelData.lod === 0 ? 0.0 : (modelData.lod === 1 ? 1.6 : 3.0)
                    property real eyeRadiusMul: modelData.lod === 2 ? 1.5 : 1.0
                    property real uViewportH: Math.max(1, swarmNode.viewportHeight)
                    property vector3d keyDir: owner.lightKeyDir
                    property vector3d fillDir: owner.lightFillDir
                    property real keyGain: 1.00
                    property real fillGain: 0.35
                    property real specGain: 1.00
                    property real unitFog: 0.30
                }
            ]
        }
    }

    Repeater3D {
        id: mergedSwarm
        objectName: "mergedSwarm"
        model: owner.mergedDescriptors
        Model {
            required property var modelData
            objectName: "instanced-merged-" + modelData.key
            source: modelData.source
            visible: !owner.coreMode && (owner.mergedCounts[modelData.key] || 0) > 0
            instancing: (modelData.lod === 0 ? owner.mergedHead0 : (modelData.lod === 1 ? owner.mergedHead1 : owner.mergedHead2))
            materials: [
                CustomMaterial {
                    shadingMode: CustomMaterial.Unshaded
                    vertexShader: "shaders/sentinel_head.vert"
                    fragmentShader: "shaders/sentinel_head.frag"
                    property real eyeGain: modelData.lod === 0 ? 1.35 : 1.15
                    property real rimGain: modelData.lod === 0 ? 0.020 : (modelData.lod === 1 ? 0.030 : 0.060)
                    property real seamGain: modelData.lod === 0 ? 0.45 : (modelData.lod === 1 ? 0.50 : 1.00)
                    property real hullMetal: 0.55
                    property real hullRough: 0.38
                    property vector3d ambSky: Qt.vector3d(0.1000, 0.1050, 0.1300)
                    property vector3d ambGround: Qt.vector3d(0.0300, 0.0300, 0.0350)
                    property real edgeGain: 1.20
                    property real eyeMinPx: modelData.lod === 0 ? 0.0 : (modelData.lod === 1 ? 1.6 : 3.0)
                    property real eyeRadiusMul: modelData.lod === 2 ? 1.5 : 1.0
                    property real uViewportH: Math.max(1, swarmNode.viewportHeight)
                    property vector3d keyDir: owner.lightKeyDir
                    property vector3d fillDir: owner.lightFillDir
                    property real keyGain: 1.00
                    property real fillGain: 0.35
                    property real specGain: 1.00
                    property real unitFog: 0.30
                }
            ]
        }
    }

    Model {
        objectName: "tentacleLod2"
        visible: !owner.coreMode && (owner.tentacleCounts["2"] || 0) > 0
        instancing: owner.tentacleLists["2"]
        source: "meshes/sentinel_tentacle_lod2_mesh.mesh"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            cullMode: Material.NoCulling
            vertexShader: "shaders/sentinel_tentacle.vert"
            fragmentShader: "shaders/sentinel_tentacle_lod2.frag"
            property real lod: 2
            property real slitGain: 1.10
            property real rimGain: 0.350
            property real ribbonLight: 1.00
            property real ribbonWidth: 1.70
            property real ribbonMinPx: 1.25
            property real uTime: owner.sceneTime
            property real uViewportH: Math.max(1, swarmNode.viewportHeight)
            property vector3d baseMetal: Qt.vector3d(Math.pow(0x2c/255.0, 2.2), Math.pow(0x2f/255.0, 2.2), Math.pow(0x36/255.0, 2.2))
            property vector3d clawMetal: Qt.vector3d(Math.pow(0x5a/255.0, 2.2), Math.pow(0x5e/255.0, 2.2), Math.pow(0x66/255.0, 2.2))
            property vector3d keyDir: owner.lightKeyDir
            property vector3d fillDir: owner.lightFillDir
            property TextureInput unitTex: TextureInput {
                texture: Texture {
                    textureData: unitTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
            property TextureInput strandTex: TextureInput {
                texture: Texture {
                    textureData: strandTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
        }
    }
    Model {
        objectName: "tentacleLod1"
        visible: !owner.coreMode && (owner.tentacleCounts["1"] || 0) > 0
        instancing: owner.tentacleLists["1"]
        source: "meshes/sentinel_tentacle_lod1_mesh.mesh"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/sentinel_tentacle.vert"
            fragmentShader: "shaders/sentinel_tentacle.frag"
            property real lod: 1
            property real slitGain: 0.55
            property real rimGain: 0.100
            property real ribbonLight: 0.5
            property real tentMetal: 0.55
            property real tentRough: 0.34
            property vector3d ambSky: Qt.vector3d(0.1000, 0.1050, 0.1300)
            property vector3d ambGround: Qt.vector3d(0.0300, 0.0300, 0.0350)
            property real edgeGain: 1.20
            property real keyGain: 1.00
            property real fillGain: 0.35
            property real specGain: 1.00
            property real unitFog: 0.30
            property real ribbonWidth: 1.0
            property real ribbonMinPx: 1.0
            property real uTime: owner.sceneTime
            property real uViewportH: Math.max(1, swarmNode.viewportHeight)
            property vector3d baseMetal: Qt.vector3d(Math.pow(0x2c/255.0, 2.2), Math.pow(0x2f/255.0, 2.2), Math.pow(0x36/255.0, 2.2))
            property vector3d clawMetal: Qt.vector3d(Math.pow(0x5a/255.0, 2.2), Math.pow(0x5e/255.0, 2.2), Math.pow(0x66/255.0, 2.2))
            property vector3d keyDir: owner.lightKeyDir
            property vector3d fillDir: owner.lightFillDir
            property TextureInput unitTex: TextureInput {
                texture: Texture {
                    textureData: unitTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
            property TextureInput strandTex: TextureInput {
                texture: Texture {
                    textureData: strandTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
        }
    }
    Model {
        objectName: "tentacleLod0"
        visible: !owner.coreMode && (owner.tentacleCounts["0"] || 0) > 0
        instancing: owner.tentacleLists["0"]
        source: "meshes/sentinel_tentacle_lod0_mesh.mesh"
        materials: CustomMaterial {
            shadingMode: CustomMaterial.Unshaded
            vertexShader: "shaders/sentinel_tentacle.vert"
            fragmentShader: "shaders/sentinel_tentacle.frag"
            property real lod: 0
            property real slitGain: 0.42
            property real rimGain: 0.080
            property real ribbonLight: 0.5
            property real tentMetal: 0.55
            property real tentRough: 0.34
            property vector3d ambSky: Qt.vector3d(0.1000, 0.1050, 0.1300)
            property vector3d ambGround: Qt.vector3d(0.0300, 0.0300, 0.0350)
            property real edgeGain: 1.20
            property real keyGain: 1.00
            property real fillGain: 0.35
            property real specGain: 1.00
            property real unitFog: 0.30
            property real ribbonWidth: 1.0
            property real ribbonMinPx: 1.0
            property real uTime: owner.sceneTime
            property real uViewportH: Math.max(1, swarmNode.viewportHeight)
            property vector3d baseMetal: Qt.vector3d(Math.pow(0x2c/255.0, 2.2), Math.pow(0x2f/255.0, 2.2), Math.pow(0x36/255.0, 2.2))
            property vector3d clawMetal: Qt.vector3d(Math.pow(0x5a/255.0, 2.2), Math.pow(0x5e/255.0, 2.2), Math.pow(0x66/255.0, 2.2))
            property vector3d keyDir: owner.lightKeyDir
            property vector3d fillDir: owner.lightFillDir
            property TextureInput unitTex: TextureInput {
                texture: Texture {
                    textureData: unitTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
            property TextureInput strandTex: TextureInput {
                texture: Texture {
                    textureData: strandTexData
                    minFilter: Texture.Nearest
                    magFilter: Texture.Nearest
                    tilingModeHorizontal: Texture.ClampToEdge
                    tilingModeVertical: Texture.ClampToEdge
                }
            }
        }
    }
}
