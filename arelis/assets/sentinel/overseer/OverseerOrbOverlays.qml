import QtQuick

Item {
    id: orbOverlays
    required property var owner
    anchors.fill: parent
    z: 2

    Repeater {
        model: owner.orbLeaders
        delegate: Rectangle {
            required property var modelData
            objectName: "OverseerOrbLeader_" + (modelData.id || index)
            z: 2
            height: 1
            width: Math.hypot((modelData.x2 || 0) - (modelData.x1 || 0), (modelData.y2 || 0) - (modelData.y1 || 0))
            x: modelData.x1 || 0
            y: (modelData.y1 || 0) - 0.5
            color: Qt.rgba(0xa4 / 255, 0x73 / 255, 0xf0 / 255, 0.6)
            rotation: Math.atan2((modelData.y2 || 0) - (modelData.y1 || 0), (modelData.x2 || 0) - (modelData.x1 || 0)) * 180 / Math.PI
            transformOrigin: Item.Left
        }
    }

    Repeater {
        model: owner.orbDots
        delegate: Rectangle {
            required property var modelData
            objectName: "OverseerOrbDot_" + (modelData.id || index)
            z: 2
            width: 6
            height: 6
            radius: 3
            color: "#d2b9f8"
            x: (modelData.x || 0) - 3
            y: (modelData.y || 0) - 3
        }
    }

    Repeater {
        model: owner.orbLabelBlocks
        delegate: Item {
            required property var modelData
            objectName: "OverseerOrbLabel_" + (modelData.id || index)
            x: modelData.x || 0
            y: modelData.y || 0
            z: 2
            width: modelData.kind === "chip" ? (modelData.w || 0) : col.implicitWidth
            height: modelData.kind === "chip" ? (modelData.h || 0) : col.implicitHeight
            Accessible.role: Accessible.StaticText
            Accessible.name: modelData.kind === "chip" ? (modelData.text || "") : ((modelData.title || "") + " " + (modelData.status || ""))

            Rectangle {
                anchors.fill: parent
                visible: modelData.kind === "chip"
                radius: 4
                color: Qt.rgba(0x14 / 255, 0x0b / 255, 0x20 / 255, 0.85)
                border.color: "#a473f0"
                border.width: 1
            }
            Text {
                visible: modelData.kind === "chip"
                anchors.centerIn: parent
                text: modelData.text || ""
                color: "#e8dcfb"
                font.family: owner.glyphFontFamily
                font.pixelSize: 15
            }
            Column {
                id: col
                visible: modelData.kind === "block"
                spacing: 1
                width: implicitWidth
                Text {
                    text: modelData.title || ""
                    color: modelData.titleColor || "#ffffff"
                    font.family: owner.hudSansFamily
                    font.pixelSize: modelData.titleSize || 25
                    font.weight: Font.Medium
                    style: Text.Outline
                    styleColor: "#0b0714"
                    anchors.horizontalCenter: modelData.align === "centre" ? parent.horizontalCenter : undefined
                }
                Text {
                    text: modelData.status || ""
                    color: modelData.statusColor || "#cdb2f7"
                    font.family: owner.hudSansFamily
                    font.pixelSize: modelData.statusSize || 18
                    style: Text.Outline
                    styleColor: "#0b0714"
                    anchors.horizontalCenter: modelData.align === "centre" ? parent.horizontalCenter : undefined
                }
            }
        }
    }

    Repeater {
        model: owner.orbChips
        delegate: Rectangle {
            required property var modelData
            objectName: "OverseerOrbChip_" + (modelData.id || index)
            x: modelData.x || 0
            y: modelData.y || 0
            z: 2
            width: modelData.w || 0
            height: modelData.h || 0
            radius: 4
            color: Qt.rgba(0x14 / 255, 0x0b / 255, 0x20 / 255, 0.85)
            border.color: "#a473f0"
            border.width: 1
            Text {
                anchors.centerIn: parent
                text: modelData.text || ""
                color: "#e8dcfb"
                font.family: owner.glyphFontFamily
                font.pixelSize: 16
            }
        }
    }

    Repeater {
        model: owner.orbGlyphs
        delegate: Text {
            required property var modelData
            objectName: "OverseerOrbGlyph_" + (modelData.id || index)
            x: (modelData.x || 0) - width / 2
            y: (modelData.y || 0) - height / 2
            z: 2
            text: modelData.text || ""
            color: Qt.rgba(0xb9 / 255, 0xa7 / 255, 0xe0 / 255, 0.78)
            font.family: owner.glyphFontFamily
            font.pixelSize: 17
            rotation: modelData.rot || 0
            transformOrigin: Item.Center
        }
    }
}
