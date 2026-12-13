import QtQuick

Item {
    id: diag
    required property var owner
    anchors.fill: parent
    z: 4

    // Named readonly values for external UIA/log reads. Transparent so
    // they do not add chrome or clipped pixels. Empty string if a live
    // property is not a number — never a fabricated default.
    Text {
        id: cameraEvidenceText
        objectName: "OverseerCameraEvidence"
        z: 4
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: owner.cameraEvidenceLabel()
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraDistance"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: Number.isFinite(owner.cameraDistance) ? String(owner.cameraDistance) : ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraPitch"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: Number.isFinite(owner.cameraPitch) ? String(owner.cameraPitch) : ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraTargetX"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: Number.isFinite(owner.cameraTargetX) ? String(owner.cameraTargetX) : ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraTargetY"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: Number.isFinite(owner.cameraTargetY) ? String(owner.cameraTargetY) : ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraTargetZ"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: Number.isFinite(owner.cameraTargetZ) ? String(owner.cameraTargetZ) : ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraSelectedUnitId"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: owner.selectedUnitId || ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraFraming"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: owner.framingName()
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerCameraMode"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: owner.cameraMode || ""
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
    Text {
        objectName: "OverseerFrameDump"
        visible: true
        color: "transparent"
        font.pixelSize: 1
        text: owner.frameDump()
        Accessible.role: Accessible.StaticText
        Accessible.ignored: false
        Accessible.name: text
    }
}
