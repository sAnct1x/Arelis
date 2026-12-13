import QtQuick
import QtQuick.Controls

Rectangle {
    id: swarmPanel
    objectName: "OverseerSwarmPanel"
    required property var hud
    // Overlay drawer from the left, over the scene. Closed by default.
    visible: hud.drawerOpen
    radius: 10
    color: hud.plateFill
    border.color: hud.plateEdge
    border.width: 1

    Column {
        anchors.fill: parent
        anchors.margins: 10
        spacing: 8

        Row {
            spacing: 8
            Text { text: "Swarm"; color: "#d8c8ff"; font.pixelSize: 16 }
            Text { text: swarmPanel.hud.titleCase(swarmPanel.hud.groupBy); color: "#a99bd6"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
        }

        TextField {
            id: searchField
            objectName: "OverseerSwarmSearch"
            width: parent.width
            height: 28
            placeholderText: "Search units"
            color: "#e0d4ff"
            placeholderTextColor: "#a090d4"
            background: Rectangle { color: "#160f2b"; border.color: "#6d4ad8"; radius: 4 }
            onTextChanged: {
                swarmPanel.hud.swarmSearch = text
                swarmPanel.hud.searchEdited(text)
            }
        }

        Row {
            spacing: 6
            Text { text: "Group"; color: "#9a86d0"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
            Repeater {
                model: ["caste", "task", "ring"]
                Rectangle {
                    required property string modelData
                    objectName: "OverseerGroup_" + modelData
                    height: 24
                    width: groupLab.implicitWidth + 14
                    radius: 4
                    color: swarmPanel.hud.groupBy === modelData ? "#2a1a4a" : "#1c1430"
                    border.color: swarmPanel.hud.groupBy === modelData ? "#8b6cf2" : "#6d4ad8"
                    Text {
                        id: groupLab
                        anchors.centerIn: parent
                        text: swarmPanel.hud.titleCase(parent.modelData)
                        color: "#e0d4ff"
                        font.pixelSize: 11
                    }
                    MouseArea {
                        anchors.fill: parent
                        onClicked: {
                            swarmPanel.hud.groupBy = parent.modelData
                            swarmPanel.hud.groupModeChosen(parent.modelData)
                        }
                    }
                }
            }
        }

        Item {
            id: swarmListFrame
            width: parent.width
            height: parent.height - 128

        ListView {
            id: swarmList
            objectName: "OverseerSwarmList"
            anchors.fill: parent
            clip: true
            reuseItems: true
            cacheBuffer: 44 * 6
            model: swarmPanel.hud.swarmRows
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            Accessible.role: Accessible.List
            Accessible.name: "Swarm units"
            property var stickyRow: null
            property bool stickyVisible: false
            function updateSticky() {
                var rows = swarmPanel.hud.swarmRows || []
                var y = contentY
                var acc = 0
                var current = null
                var currentY = 0
                for (var i = 0; i < rows.length; i++) {
                    if (rows[i] && rows[i].kind === "header") {
                        if (acc <= y + 0.5) {
                            current = rows[i]
                            currentY = acc
                        }
                    }
                    acc += 44
                }
                stickyRow = current
                stickyVisible = !!(current && y > currentY + 1)
            }
            onContentYChanged: updateSticky()
            onModelChanged: updateSticky()
            Component.onCompleted: updateSticky()
            ScrollBar.vertical: ScrollBar {
                objectName: "OverseerSwarmScrollBar"
                policy: swarmList.contentHeight > swarmList.height ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
                Accessible.name: "Swarm list scroll bar"
                implicitWidth: 8
                contentItem: Rectangle {
                    objectName: "OverseerSwarmScrollThumb"
                    implicitWidth: 8
                    implicitHeight: 32
                    radius: 4
                    color: "#8b6cf2"
                }
                background: Rectangle {
                    objectName: "OverseerSwarmScrollTrack"
                    implicitWidth: 8
                    radius: 4
                    color: "#1c1430"
                }
            }
            delegate: Rectangle {
                id: rowBox
                required property var modelData
                required property int index
                width: swarmList.width
                height: 44
                readonly property string rowLabel: modelData.kind === "header"
                      ? (modelData.key + " " + modelData.count + " (" + modelData.active + " active)")
                      : (String(modelData.unit_id || "") + "  " + (modelData.role || "") + "  " + (modelData.state || ""))
                objectName: modelData.kind === "header"
                            ? ("OverseerSwarmHeader_" + String(modelData.key || index))
                            : ("OverseerSwarmRow_" + String(modelData.unit_id || index))
                Accessible.role: modelData.kind === "header" ? Accessible.Grouping : Accessible.ListItem
                Accessible.name: rowBox.rowLabel
                Accessible.description: modelData.kind === "header"
                                        ? "Toggle swarm group"
                                        : "Select this sentinel"
                Accessible.selectable: modelData.kind === "unit"
                Accessible.selected: modelData.kind === "unit" && modelData.unit_id === swarmPanel.hud.selectedUnitId
                Accessible.focusable: true
                Accessible.onPressAction: rowBox.invokeRow()
                color: {
                    if (modelData.kind === "header")
                        return "#1a1030"
                    if (modelData.unit_id === swarmPanel.hud.selectedUnitId)
                        return "#2a1a4a"
                    return "transparent"
                }
                border.color: modelData.unit_id === swarmPanel.hud.selectedUnitId ? "#8b6cf2" : "transparent"
                border.width: modelData.unit_id === swarmPanel.hud.selectedUnitId ? 1 : 0
                function invokeRow() {
                    if (modelData.kind === "header")
                        swarmPanel.hud.headerToggled(modelData.key)
                    else if (modelData.unit_id)
                        swarmPanel.hud.unitChosen(modelData.unit_id)
                }
                Row {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 8
                    spacing: 8
                    Rectangle {
                        visible: modelData.kind === "unit"
                        width: 8
                        height: 8
                        radius: 4
                        color: modelData.color || "#e0d4ff"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        width: parent.width - 24
                        elide: Text.ElideRight
                        color: "#e0d4ff"
                        font.pixelSize: 13
                        anchors.verticalCenter: parent.verticalCenter
                        text: rowBox.rowLabel
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: rowBox.invokeRow()
                }
            }
        }
        Rectangle {
            id: stickyHeader
            objectName: "OverseerSwarmStickyHeader"
            visible: swarmList.stickyVisible
            width: parent.width
            height: 44
            z: 2
            color: "#1a1030"
            Accessible.role: Accessible.Grouping
            Accessible.name: stickyHeader.rowLabel
            readonly property string rowLabel: (swarmList.stickyRow && swarmList.stickyRow.key)
                  ? (swarmList.stickyRow.key + " " + swarmList.stickyRow.count + " (" + swarmList.stickyRow.active + " active)")
                  : ""
            Text {
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                elide: Text.ElideRight
                color: "#e0d4ff"
                font.pixelSize: 13
                verticalAlignment: Text.AlignVCenter
                text: stickyHeader.rowLabel
            }
            MouseArea {
                anchors.fill: parent
                onClicked: {
                    if (swarmList.stickyRow && swarmList.stickyRow.key)
                        swarmPanel.hud.headerToggled(swarmList.stickyRow.key)
                }
            }
        }
        }
        Row {
            objectName: "OverseerSwarmFooter"
            spacing: 8
            Rectangle {
                objectName: "OverseerFooter_deploy"
                height: 28
                width: deployLab.implicitWidth + 16
                radius: 4
                color: "#1c1430"
                border.color: "#8b6cf2"
                Accessible.name: "Deploy"
                Accessible.role: Accessible.Button
                Accessible.onPressAction: swarmPanel.hud.hudCommand("deploy", {
                    unit_id: swarmPanel.hud.selectedUnitId,
                    caste: swarmPanel.hud.inspector && swarmPanel.hud.inspector.caste
                })
                Text {
                    id: deployLab
                    anchors.centerIn: parent
                    text: "Deploy"
                    color: "#e0d4ff"
                    font.pixelSize: 12
                }
                MouseArea {
                    id: deployArea
                    anchors.fill: parent
                    onClicked: swarmPanel.hud.hudCommand("deploy", {
                        unit_id: swarmPanel.hud.selectedUnitId,
                        caste: swarmPanel.hud.inspector && swarmPanel.hud.inspector.caste
                    })
                }
            }
            Rectangle {
                objectName: "OverseerFooter_recall"
                height: 28
                width: footerRecallLab.implicitWidth + 16
                radius: 4
                color: "#1c1430"
                border.color: "#8b6cf2"
                enabled: false
                Accessible.name: "Recall (unavailable)"
                Accessible.role: Accessible.Button
                Text {
                    id: footerRecallLab
                    anchors.centerIn: parent
                    text: "Recall (unavailable)"
                    color: "#e0d4ff"
                    font.pixelSize: 12
                }
                MouseArea {
                    id: footerRecallArea
                    anchors.fill: parent
                    enabled: false
                }
            }
        }
    }
}
