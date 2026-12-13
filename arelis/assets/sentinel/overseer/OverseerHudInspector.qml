import QtQuick
import QtQuick.Controls

Rectangle {
    id: inspectorPanel
    objectName: "OverseerInspector"
    required property var hud
    property real dispatchBarY: 0
    // Rank 3: dock outside the free well, only while a unit is selected.
    visible: hud.inspectorOpen && !!(hud.inspector && hud.inspector.unit_id)
    width: 360
    // Cap: Iris y 1050 (946 below the dock top) and above the dispatch bar.
    height: Math.min(
        dockBody.implicitHeight + 32,
        Math.max(0, dispatchBarY - 16 - y),
        946
    )
    radius: 12
    color: hud.plateFill
    border.color: hud.plateEdge
    border.width: 1
    clip: true
    Accessible.role: Accessible.Pane
    Accessible.name: hud.inspectorHeading()

    Flickable {
        id: dockFlick
        anchors.fill: parent
        anchors.margins: 16
        contentWidth: width
        contentHeight: dockBody.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick

    Column {
        id: dockBody
        width: dockFlick.width
        spacing: 0

        Item {
            width: parent.width
            height: 28
            Rectangle {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                width: 10
                height: 10
                radius: 5
                color: inspectorPanel.hud.inspectorCasteColor()
            }
            Text {
                id: inspectorTitle
                objectName: "OverseerInspectorTitle"
                anchors.left: parent.left
                anchors.leftMargin: 18
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - 18 - 28
                text: inspectorPanel.hud.inspectorHeading()
                color: "#e0d4ff"
                font.pixelSize: 18
                font.weight: Font.Medium
                font.family: "monospace"
                elide: Text.ElideRight
                Accessible.role: Accessible.StaticText
                Accessible.name: text
            }
            Rectangle {
                objectName: "OverseerInspectorDeselect"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 24
                height: 24
                radius: 12
                color: "transparent"
                border.color: "#2f2358"
                border.width: 1
                Accessible.role: Accessible.Button
                Accessible.name: "Deselect"
                Text {
                    anchors.centerIn: parent
                    text: "\u00d7"
                    color: "#a99bd6"
                    font.pixelSize: 16
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: inspectorPanel.hud.unitChosen("")
                }
            }
        }

        Text {
            objectName: "OverseerInspectorRole"
            width: parent.width
            topPadding: 8
            text: inspectorPanel.hud.inspectorRoleLine()
            color: "#a99bd6"
            font.pixelSize: 14
        }

        Item {
            width: parent.width
            height: (inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.state_label) ? 30 : 8
            Rectangle {
                objectName: "OverseerInspectorStateChip"
                visible: !!(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.state_label)
                anchors.left: parent.left
                anchors.top: parent.top
                anchors.topMargin: 8
                height: 22
                width: stateChipLab.implicitWidth + 20
                radius: 11
                color: "#1d1438"
                Text {
                    id: stateChipLab
                    anchors.centerIn: parent
                    text: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.state_label
                          ? String(inspectorPanel.hud.inspector.state_label) : ""
                    color: "#c4b5f0"
                    font.pixelSize: 12
                    font.weight: Font.Medium
                }
            }
        }

        Rectangle {
            width: parent.width
            height: 1
            color: "#2f2358"
        }

        Text {
            width: parent.width
            topPadding: 16
            bottomPadding: 8
            text: "LIVE"
            color: "#a99bd6"
            font.pixelSize: 12
            font.weight: Font.Medium
        }

        Column {
            objectName: "OverseerInspectorLive"
            width: parent.width
            spacing: 0
            Repeater {
                model: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.live ? inspectorPanel.hud.inspector.live : []
                Item {
                    required property var modelData
                    objectName: "OverseerInspectorRow_" + modelData.key
                    width: parent.width
                    height: 28
                    Accessible.role: Accessible.StaticText
                    Accessible.name: modelData.label + ": " + modelData.value
                    Text {
                        anchors.left: parent.left
                        anchors.verticalCenter: parent.verticalCenter
                        width: 112
                        text: modelData.label
                        color: "#a99bd6"
                        font.pixelSize: 14
                    }
                    Text {
                        objectName: "OverseerInspector_" + modelData.key
                        anchors.left: parent.left
                        anchors.leftMargin: 112
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        text: String(modelData.value)
                        color: "#e0d4ff"
                        font.pixelSize: 14
                        font.weight: Font.Medium
                        elide: Text.ElideRight
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: missingBox.visible ? 8 : 0
        }

        Rectangle {
            id: missingBox
            objectName: "OverseerInspectorMissing"
            visible: !!(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.missing && inspectorPanel.hud.inspector.missing.length)
            width: parent.width
            height: 72
            radius: 8
            color: "transparent"
            border.color: "#3b2d6e"
            border.width: 1
            // Dashed look: short ticks along the top edge.
            Row {
                anchors.left: parent.left
                anchors.leftMargin: 8
                anchors.top: parent.top
                spacing: 6
                Repeater {
                    model: 28
                    Rectangle { width: 4; height: 1; color: "#0e0920" }
                }
            }
            Column {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                spacing: 4
                Text {
                    width: parent.width
                    text: "Not reported by the hive yet"
                    color: "#a99bd6"
                    font.pixelSize: 13
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }
                Text {
                    objectName: "OverseerInspectorMissingList"
                    width: parent.width
                    text: inspectorPanel.hud.missingFieldsText()
                    color: "#8a7bbf"
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }
            }
        }

        Text {
            width: parent.width
            topPadding: 20
            bottomPadding: 8
            text: "CAPABILITIES"
            color: "#a99bd6"
            font.pixelSize: 12
            font.weight: Font.Medium
        }

        Flow {
            objectName: "OverseerInspectorCapabilities"
            width: parent.width
            spacing: 8
            Repeater {
                model: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.capabilities ? inspectorPanel.hud.inspector.capabilities : []
                Rectangle {
                    required property var modelData
                    height: 24
                    width: capLab.implicitWidth + 16
                    radius: 6
                    color: "#1d1438"
                    Text {
                        id: capLab
                        anchors.centerIn: parent
                        text: String(modelData)
                        color: "#c4b5f0"
                        font.pixelSize: 12
                        font.family: "monospace"
                    }
                }
            }
            Text {
                visible: !(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.capabilities && inspectorPanel.hud.inspector.capabilities.length)
                text: "None listed"
                color: "#8a7bbf"
                font.pixelSize: 13
            }
        }

        Text {
            width: parent.width
            topPadding: 20
            bottomPadding: 8
            text: "ACTIONS"
            color: "#a99bd6"
            font.pixelSize: 12
            font.weight: Font.Medium
        }

        Grid {
            id: actionGrid
            objectName: "OverseerInspectorActions"
            width: parent.width
            columns: 2
            columnSpacing: 8
            rowSpacing: 8

            Rectangle {
                objectName: "OverseerAction_focus"
                height: 36
                width: (actionGrid.width - 8) / 2
                radius: 8
                color: inspectorPanel.hud.unitFocused ? "#5b3fc4" : "#160f2b"
                border.color: inspectorPanel.hud.unitFocused ? "#5b3fc4" : "#6d4ad8"
                border.width: 1
                enabled: !!(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.unit_id)
                Accessible.role: Accessible.Button
                Accessible.name: inspectorPanel.hud.unitFocused ? "Focused" : "Focus"
                Accessible.onPressAction: inspectorPanel.hud.hudCommand("focus", {
                    unit_id: inspectorPanel.hud.selectedUnitId,
                    caste: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.caste
                })
                Text {
                    anchors.centerIn: parent
                    text: inspectorPanel.hud.unitFocused ? "Focused" : "Focus"
                    color: inspectorPanel.hud.unitFocused ? "#f4efff" : "#e0d4ff"
                    font.pixelSize: 14
                    font.weight: Font.Bold
                }
                MouseArea {
                    anchors.fill: parent
                    enabled: parent.enabled
                    cursorShape: Qt.PointingHandCursor
                    onClicked: inspectorPanel.hud.hudCommand("focus", {
                        unit_id: inspectorPanel.hud.selectedUnitId,
                        caste: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.caste
                    })
                }
            }

            Rectangle {
                objectName: "OverseerAction_fitSwarm"
                height: 36
                width: (actionGrid.width - 8) / 2
                radius: 8
                color: "#160f2b"
                border.color: "#6d4ad8"
                border.width: 1
                enabled: true
                Accessible.role: Accessible.Button
                Accessible.name: "Fit swarm"
                Accessible.onPressAction: inspectorPanel.hud.hudCommand("fit_swarm", {})
                Text {
                    anchors.centerIn: parent
                    text: "Fit swarm"
                    color: "#e0d4ff"
                    font.pixelSize: 14
                    font.weight: Font.Medium
                }
                MouseArea {
                    anchors.fill: parent
                    enabled: parent.enabled
                    cursorShape: Qt.PointingHandCursor
                    onClicked: inspectorPanel.hud.hudCommand("fit_swarm", {})
                }
            }

            Rectangle {
                objectName: "OverseerAction_retask"
                height: 36
                width: (actionGrid.width - 8) / 2
                radius: 8
                color: "transparent"
                border.color: "#2f2358"
                border.width: 1
                enabled: false
                Accessible.role: Accessible.Button
                Accessible.name: "Retask"
                Accessible.description: inspectorPanel.hud.retaskTipText
                HoverHandler { id: retaskHover }
                ToolTip.visible: retaskHover.hovered
                ToolTip.delay: 400
                ToolTip.text: inspectorPanel.hud.retaskTipText
                Row {
                    anchors.centerIn: parent
                    spacing: 6
                    Text {
                        text: "Retask"
                        color: "#8a7bbf"
                        font.pixelSize: 14
                        font.weight: Font.Medium
                    }
                    Text {
                        text: "\u24d8"
                        color: "#8a7bbf"
                        font.pixelSize: 12
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
                MouseArea { anchors.fill: parent; enabled: false }
            }

            Rectangle {
                objectName: "OverseerAction_recall"
                height: 36
                width: (actionGrid.width - 8) / 2
                radius: 8
                color: recallMouse.containsMouse && enabled ? "#261a44" : "transparent"
                border.color: enabled ? "#8b6cf2" : "#2f2358"
                border.width: 1
                enabled: inspectorPanel.hud.selectedUnitId !== ""
                Accessible.role: Accessible.Button
                Accessible.name: "Recall"
                Accessible.description: inspectorPanel.hud.recallTipText
                HoverHandler { id: recallHover }
                ToolTip.visible: recallHover.hovered
                ToolTip.delay: 400
                ToolTip.text: inspectorPanel.hud.recallTipText
                Text {
                    anchors.centerIn: parent
                    text: "Recall"
                    color: parent.enabled ? "#e0d4ff" : "#8a7bbf"
                    font.pixelSize: 14
                    font.weight: Font.Medium
                }
                MouseArea {
                    id: recallMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    enabled: parent.enabled
                    cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: inspectorPanel.hud.hudCommand("recall", { unit_id: inspectorPanel.hud.selectedUnitId })
                }
            }

            Rectangle {
                objectName: "OverseerAction_retire"
                height: 36
                width: (actionGrid.width - 8) / 2
                radius: 8
                color: "transparent"
                border.color: "#ff6b9a"
                border.width: 1
                Accessible.role: Accessible.Button
                Accessible.name: inspectorPanel.hud.retireArmed ? "Confirm retire" : "Retire"
                Text {
                    anchors.centerIn: parent
                    text: inspectorPanel.hud.retireArmed ? "Confirm retire" : "Retire"
                    color: "#ff6b9a"
                    font.pixelSize: 14
                    font.weight: Font.Medium
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (!inspectorPanel.hud.retireArmed) {
                            inspectorPanel.hud.retireArmed = true
                            inspectorPanel.hud.restartRetireArm()
                            return
                        }
                        inspectorPanel.hud.clearRetireArm()
                        inspectorPanel.hud.hudCommand("retire", {
                            unit_id: inspectorPanel.hud.selectedUnitId,
                            caste: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.caste,
                            query: inspectorPanel.hud.missionQuery
                        })
                    }
                }
            }
        }

        Text {
            width: parent.width
            topPadding: 20
            bottomPadding: 8
            text: "RECENT EVENTS"
            color: "#a99bd6"
            font.pixelSize: 12
            font.weight: Font.Medium
        }

        Column {
            objectName: "OverseerInspectorRecent"
            width: parent.width
            spacing: 4
            visible: !!(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.recent && inspectorPanel.hud.inspector.recent.length)
            Repeater {
                model: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.recent ? inspectorPanel.hud.inspector.recent : []
                Text {
                    required property var modelData
                    width: parent.width
                    text: (modelData.time ? modelData.time + "  " : "") + String(modelData.message || "")
                    color: "#a99bd6"
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }
            }
        }

        Text {
            objectName: "OverseerInspectorRecentEmpty"
            width: parent.width
            visible: !(inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.recent && inspectorPanel.hud.inspector.recent.length)
            text: "None from this unit this session."
            color: "#8a7bbf"
            font.pixelSize: 13
            bottomPadding: 0
        }

        // Footer: where this unit's task came from, when that is known.
        Text {
            objectName: "OverseerInspectorOrigin"
            width: parent.width
            visible: text.length > 0
            topPadding: 12
            text: inspectorPanel.hud.inspector && inspectorPanel.hud.inspector.origin ? String(inspectorPanel.hud.inspector.origin) : ""
            color: "#cdb2f7"
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }
    }
    } // dockFlick
}
