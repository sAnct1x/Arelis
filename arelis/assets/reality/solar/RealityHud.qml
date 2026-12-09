import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: hudRoot
    objectName: "RealityHud"

    property bool navOpen: true
    property bool inspectorOpen: true
    property int rightTab: 0 // 0 = Inspect, 1 = Simulate
    property bool datePickerOpen: false
    property string searchQuery: ""
    property real dvMagMs: 1000.0

    readonly property color glassBg: "#cc0e0a1c"
    readonly property color glassCard: "#b8140f26"
    readonly property color borderCol: "#3da78bfa"
    readonly property color accentCol: "#a78bfa"
    readonly property color cyanCol: "#67e8f9"
    readonly property color amberCol: "#fbbf24"
    readonly property color textPrimary: "#f3eeff"
    readonly property color textMuted: "#9ca3c4"

    component PillButton: Rectangle {
        id: pb
        property string label: ""
        property bool active: false
        property color activeColor: hudRoot.accentCol
        signal clicked()

        implicitHeight: 28
        implicitWidth: pbText.implicitWidth + 18
        radius: 6
        color: active ? Qt.rgba(activeColor.r, activeColor.g, activeColor.b, 0.24)
                      : (pbMouse.containsMouse ? "#28a78bfa" : "#161129")
        border.width: 1
        border.color: active ? activeColor : (pbMouse.containsMouse ? "#66a78bfa" : hudRoot.borderCol)

        Text {
            id: pbText
            anchors.centerIn: parent
            text: pb.label
            font.pixelSize: 11
            font.weight: pb.active ? Font.DemiBold : Font.Normal
            color: pb.active ? hudRoot.textPrimary : "#d6ceee"
        }
        MouseArea {
            id: pbMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: pb.clicked()
        }
    }

    // =========================================================================
    // TOP BAR
    // =========================================================================
    Rectangle {
        id: topBar
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 12
        height: 44
        radius: 10
        color: hudRoot.glassBg
        border.width: 1
        border.color: hudRoot.borderCol

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 10
            spacing: 10

            Text {
                text: "REALITY"
                font.pixelSize: 13
                font.letterSpacing: 2.2
                font.weight: Font.DemiBold
                color: hudRoot.textPrimary
            }

            Rectangle {
                implicitHeight: 22
                implicitWidth: modeLbl.implicitWidth + 14
                radius: 11
                color: (solarCtrl && solarCtrl.isSandbox) ? "#33fbbf24" : "#2667e8f9"
                border.width: 1
                border.color: (solarCtrl && solarCtrl.isSandbox) ? hudRoot.amberCol : hudRoot.cyanCol
                Text {
                    id: modeLbl
                    anchors.centerIn: parent
                    text: solarCtrl ? solarCtrl.modeText : "REAL SKY · DE440s"
                    font.pixelSize: 10
                    font.weight: Font.DemiBold
                    color: (solarCtrl && solarCtrl.isSandbox) ? "#fde68a" : "#cffafe"
                }
            }

            // Clickable Live Clock (toggles UTC / Local)
            Rectangle {
                implicitHeight: 26
                implicitWidth: clockLbl.implicitWidth + 16
                radius: 6
                color: clockMouse.containsMouse ? "#24a78bfa" : "#141026"
                border.width: 1
                border.color: hudRoot.borderCol
                Text {
                    id: clockLbl
                    anchors.centerIn: parent
                    text: solarCtrl ? solarCtrl.clockText : ""
                    font.family: "Consolas, Space Mono, monospace"
                    font.pixelSize: 12
                    color: hudRoot.textPrimary
                }
                MouseArea {
                    id: clockMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (solarCtrl) solarCtrl.toggleClockZone()
                }
            }

            PillButton {
                label: "LIVE NOW"
                active: solarCtrl ? solarCtrl.isLive : false
                activeColor: "#34d399"
                onClicked: if (solarCtrl) solarCtrl.snapNow()
            }

            Item { Layout.fillWidth: true }

            PillButton {
                label: "Orbits"
                active: solarCtrl ? solarCtrl.showOrbits : true
                onClicked: if (solarCtrl) solarCtrl.toggleOrbits()
            }
            PillButton {
                label: "Labels"
                active: solarCtrl ? solarCtrl.showLabels : true
                onClicked: if (solarCtrl) solarCtrl.toggleLabels()
            }
            PillButton {
                label: "Moons"
                active: solarCtrl ? solarCtrl.showMoons : true
                onClicked: if (solarCtrl) solarCtrl.toggleMoons()
            }
            PillButton {
                label: "Grid"
                active: solarCtrl ? solarCtrl.showGrid : false
                onClicked: if (solarCtrl) solarCtrl.toggleGrid()
            }
            PillButton {
                label: (solarCtrl && solarCtrl.scaleMode === "true") ? "Scale: 1:1" : "Scale: Smart"
                active: solarCtrl && solarCtrl.scaleMode === "true"
                onClicked: if (solarCtrl) solarCtrl.toggleScaleMode()
            }
            PillButton {
                label: "Earth Zone"
                active: false
                activeColor: hudRoot.cyanCol
                onClicked: if (solarCtrl) solarCtrl.requestEnterEarth()
            }
            PillButton {
                label: "Hands"
                active: false
                onClicked: if (solarCtrl) solarCtrl.requestHands()
            }

            // Close button
            Rectangle {
                width: 28
                height: 28
                radius: 14
                color: closeMouse.containsMouse ? "#44ef4444" : "#22a78bfa"
                border.width: 1
                border.color: closeMouse.containsMouse ? "#f87171" : hudRoot.borderCol
                Text {
                    anchors.centerIn: parent
                    text: "×"
                    font.pixelSize: 16
                    color: hudRoot.textPrimary
                }
                MouseArea {
                    id: closeMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (solarCtrl) solarCtrl.requestClose()
                }
            }
        }
    }

    // =========================================================================
    // LEFT COLLAPSIBLE NAVIGATOR (Body Roster + Search + Crisp Vector Icons)
    // =========================================================================
    Rectangle {
        id: navPanel
        anchors.top: topBar.bottom
        anchors.left: parent.left
        anchors.bottom: transportBar.top
        anchors.margins: 12
        width: hudRoot.navOpen ? 236 : 36
        radius: 10
        color: hudRoot.glassBg
        border.width: 1
        border.color: hudRoot.borderCol

        Behavior on width { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 10
            spacing: 8
            visible: hudRoot.navOpen

            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: "BODIES"
                    font.pixelSize: 10
                    font.letterSpacing: 1.6
                    font.weight: Font.DemiBold
                    color: hudRoot.textMuted
                }
                Item { Layout.fillWidth: true }
                PillButton {
                    label: "Overview"
                    implicitHeight: 22
                    onClicked: if (solarCtrl) solarCtrl.frameOverview()
                }
                PillButton {
                    label: "‹"
                    implicitHeight: 22
                    implicitWidth: 24
                    onClicked: hudRoot.navOpen = false
                }
            }

            TextField {
                id: searchInput
                Layout.fillWidth: true
                implicitHeight: 28
                placeholderText: "Search planet, moon..."
                placeholderTextColor: "#756e96"
                color: hudRoot.textPrimary
                font.pixelSize: 11
                leftPadding: 8
                rightPadding: 8
                background: Rectangle {
                    radius: 6
                    color: "#151026"
                    border.width: 1
                    border.color: searchInput.activeFocus ? hudRoot.accentCol : hudRoot.borderCol
                }
                onTextChanged: hudRoot.searchQuery = text.trim().toLowerCase()
            }

            ListView {
                id: rosterList
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 3
                model: {
                    const rows = solarCtrl ? solarCtrl.roster : []
                    if (!hudRoot.searchQuery)
                        return rows
                    return rows.filter(function (r) {
                        return r.name.toLowerCase().indexOf(hudRoot.searchQuery) >= 0
                            || r.kind.toLowerCase().indexOf(hudRoot.searchQuery) >= 0
                    })
                }
                delegate: Rectangle {
                    id: rowRect
                    required property var modelData
                    width: rosterList.width
                    height: 30
                    radius: 6
                    color: modelData.selected ? "#32a78bfa"
                           : (rowMouse.containsMouse ? "#1ea78bfa" : "transparent")
                    border.width: modelData.focused ? 1 : 0
                    border.color: "#88a78bfa"

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: modelData.kind === "moon" ? 18 : 8
                        anchors.rightMargin: 8
                        spacing: 8

                        // Crisp vector planet / star / ring badge
                        Item {
                            width: 16
                            height: 16
                            Rectangle {
                                anchors.centerIn: parent
                                width: rowRect.modelData.kind === "star" ? 12 : (rowRect.modelData.kind === "moon" ? 7 : 10)
                                height: width
                                radius: width / 2
                                color: rowRect.modelData.color
                                border.width: rowRect.modelData.kind === "star" ? 2 : 0
                                border.color: "#66ffcc55"
                            }
                            Rectangle {
                                visible: !!rowRect.modelData.hasRing
                                anchors.centerIn: parent
                                width: 16
                                height: 4
                                radius: 2
                                rotation: -20
                                color: "transparent"
                                border.width: 1.2
                                border.color: "#ebd49e"
                            }
                        }

                        Text {
                            text: rowRect.modelData.name
                            font.pixelSize: 12
                            font.weight: rowRect.modelData.selected ? Font.DemiBold : Font.Normal
                            color: hudRoot.textPrimary
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        Text {
                            text: rowRect.modelData.dist
                            font.family: "Consolas, Space Mono, monospace"
                            font.pixelSize: 10
                            color: hudRoot.textMuted
                        }
                    }

                    MouseArea {
                        id: rowMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (solarCtrl) solarCtrl.selectBody(rowRect.modelData.name)
                        onDoubleClicked: if (solarCtrl) solarCtrl.flyToBody(rowRect.modelData.name)
                    }
                }
            }
        }

        // Collapsed expand button
        MouseArea {
            anchors.fill: parent
            visible: !hudRoot.navOpen
            cursorShape: Qt.PointingHandCursor
            onClicked: hudRoot.navOpen = true
            Text {
                anchors.centerIn: parent
                text: "›"
                font.pixelSize: 16
                color: hudRoot.textPrimary
            }
        }
    }

    // =========================================================================
    // RIGHT COLLAPSIBLE INSPECTOR & SIMULATION STUDIO
    // =========================================================================
    Rectangle {
        id: rightPanel
        anchors.top: topBar.bottom
        anchors.right: parent.right
        anchors.bottom: transportBar.top
        anchors.margins: 12
        width: hudRoot.inspectorOpen ? 296 : 36
        radius: 10
        color: hudRoot.glassBg
        border.width: 1
        border.color: hudRoot.borderCol

        Behavior on width { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 10
            visible: hudRoot.inspectorOpen

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                PillButton {
                    label: "Inspect"
                    active: hudRoot.rightTab === 0
                    Layout.fillWidth: true
                    onClicked: hudRoot.rightTab = 0
                }
                PillButton {
                    label: "Simulate"
                    active: hudRoot.rightTab === 1
                    activeColor: hudRoot.amberCol
                    Layout.fillWidth: true
                    onClicked: hudRoot.rightTab = 1
                }
                PillButton {
                    label: "›"
                    implicitWidth: 26
                    onClicked: hudRoot.inspectorOpen = false
                }
            }

            // TAB 0: INSPECT TELEMETRY
            Flickable {
                visible: hudRoot.rightTab === 0
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentHeight: inspectCol.implicitHeight
                clip: true

                ColumnLayout {
                    id: inspectCol
                    width: parent.width
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        ColumnLayout {
                            spacing: 2
                            Text {
                                text: (solarCtrl && solarCtrl.selectedInfo.name) ? solarCtrl.selectedInfo.name : "Earth"
                                font.pixelSize: 18
                                font.weight: Font.DemiBold
                                color: hudRoot.textPrimary
                            }
                            Text {
                                text: (solarCtrl && solarCtrl.selectedInfo.kind)
                                      ? (solarCtrl.selectedInfo.kind + " · orbits " + solarCtrl.selectedInfo.about)
                                      : ""
                                font.pixelSize: 11
                                color: hudRoot.textMuted
                            }
                        }
                        Item { Layout.fillWidth: true }
                        PillButton {
                            label: "Fly To"
                            active: true
                            onClicked: if (solarCtrl) solarCtrl.flyToBody(solarCtrl.selectedName)
                        }
                    }

                    PillButton {
                        visible: !!(solarCtrl && solarCtrl.selectedInfo.isEarth)
                        Layout.fillWidth: true
                        implicitHeight: 32
                        label: "Enter Earth Zone"
                        active: true
                        activeColor: hudRoot.cyanCol
                        onClicked: if (solarCtrl) solarCtrl.requestEnterEarth()
                    }

                    Rectangle { Layout.fillWidth: true; height: 1; color: "#22a78bfa" }

                    Repeater {
                        model: solarCtrl ? [
                            ["Distance", solarCtrl.selectedInfo.dist || "—"],
                            ["Orbital Speed", solarCtrl.selectedInfo.speed || "—"],
                            ["Semi-Major Axis", solarCtrl.selectedInfo.aAu || "—"],
                            ["Orbital Period", solarCtrl.selectedInfo.period || "—"],
                            ["Eccentricity", solarCtrl.selectedInfo.ecc || "—"],
                            ["Inclination", solarCtrl.selectedInfo.inc || "—"],
                            ["Mean Radius", solarCtrl.selectedInfo.radius || "—"],
                            ["Mass", solarCtrl.selectedInfo.mass || "—"],
                            ["Surface Gravity", solarCtrl.selectedInfo.gravity || "—"],
                            ["Sun Light-Time", solarCtrl.selectedInfo.lightTime || "—"],
                            ["IAS15 ΔE/E₀", solarCtrl.selectedInfo.energyErr || "0"],
                        ] : []
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            Text {
                                text: modelData[0]
                                font.pixelSize: 11
                                color: hudRoot.textMuted
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: modelData[1]
                                font.family: "Consolas, Space Mono, monospace"
                                font.pixelSize: 11
                                color: hudRoot.textPrimary
                            }
                        }
                    }
                }
            }

            // TAB 1: UNIVERSE SANDBOX SIMULATION STUDIO
            Flickable {
                visible: hudRoot.rightTab === 1
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentHeight: simCol.implicitHeight
                clip: true

                ColumnLayout {
                    id: simCol
                    width: parent.width
                    spacing: 10

                    // Reset to real sky
                    PillButton {
                        Layout.fillWidth: true
                        implicitHeight: 32
                        label: "Reset to Live Sky (DE440s NOW)"
                        active: solarCtrl ? solarCtrl.isSandbox : false
                        activeColor: "#34d399"
                        onClicked: if (solarCtrl) solarCtrl.resetToLive()
                    }

                    // Mass multiplier for selected body
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                text: "MASS · " + (solarCtrl ? solarCtrl.selectedName : "Sun")
                                font.pixelSize: 10
                                font.letterSpacing: 1.2
                                font.weight: Font.DemiBold
                                color: hudRoot.textMuted
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: (solarCtrl && solarCtrl.selectedInfo.massScale !== undefined)
                                      ? (Number(solarCtrl.selectedInfo.massScale).toFixed(2) + "×")
                                      : "1.00×"
                                font.family: "Consolas, monospace"
                                font.pixelSize: 11
                                color: hudRoot.amberCol
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Repeater {
                                model: [0.1, 0.5, 1.0, 2.0, 5.0, 10.0]
                                delegate: PillButton {
                                    required property real modelData
                                    label: modelData + "×"
                                    implicitHeight: 24
                                    Layout.fillWidth: true
                                    active: solarCtrl && solarCtrl.selectedInfo.massScale !== undefined
                                            && Math.abs(Number(solarCtrl.selectedInfo.massScale) - modelData) < 0.05
                                    activeColor: hudRoot.amberCol
                                    onClicked: if (solarCtrl) solarCtrl.setBodyMassScale(solarCtrl.selectedName, modelData)
                                }
                            }
                        }
                    }

                    // Orbital Delta-V impulse burns
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            text: "ORBITAL BURN (Δv) · " + (solarCtrl ? solarCtrl.selectedName : "Earth")
                            font.pixelSize: 10
                            font.letterSpacing: 1.2
                            font.weight: Font.DemiBold
                            color: hudRoot.textMuted
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Repeater {
                                model: [
                                    ["0.5 km/s", 500],
                                    ["2 km/s", 2000],
                                    ["5 km/s", 5000],
                                    ["15 km/s", 15000],
                                ]
                                delegate: PillButton {
                                    required property var modelData
                                    label: modelData[0]
                                    implicitHeight: 24
                                    Layout.fillWidth: true
                                    active: hudRoot.dvMagMs === modelData[1]
                                    onClicked: hudRoot.dvMagMs = modelData[1]
                                }
                            }
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 2
                            rowSpacing: 4
                            columnSpacing: 4
                            PillButton {
                                label: "+ Prograde"
                                Layout.fillWidth: true
                                onClicked: if (solarCtrl) solarCtrl.applyDeltaV(solarCtrl.selectedName, hudRoot.dvMagMs, 0, 0)
                            }
                            PillButton {
                                label: "- Retrograde"
                                Layout.fillWidth: true
                                onClicked: if (solarCtrl) solarCtrl.applyDeltaV(solarCtrl.selectedName, -hudRoot.dvMagMs, 0, 0)
                            }
                            PillButton {
                                label: "+ Outward"
                                Layout.fillWidth: true
                                onClicked: if (solarCtrl) solarCtrl.applyDeltaV(solarCtrl.selectedName, 0, hudRoot.dvMagMs, 0)
                            }
                            PillButton {
                                label: "+ Inclination"
                                Layout.fillWidth: true
                                onClicked: if (solarCtrl) solarCtrl.applyDeltaV(solarCtrl.selectedName, 0, 0, hudRoot.dvMagMs)
                            }
                        }
                    }

                    // Spawn Objects
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            text: "SPAWN BODY"
                            font.pixelSize: 10
                            font.letterSpacing: 1.2
                            font.weight: Font.DemiBold
                            color: hudRoot.textMuted
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 2
                            rowSpacing: 4
                            columnSpacing: 4
                            Repeater {
                                model: [
                                    ["Rogue Star", "rogue_star"],
                                    ["Hot Jupiter", "hot_jupiter"],
                                    ["Earth Twin", "earth_twin"],
                                    ["Comet", "comet"],
                                    ["Asteroid", "asteroid"],
                                    ["Probe", "probe"],
                                ]
                                delegate: PillButton {
                                    required property var modelData
                                    label: "+ " + modelData[0]
                                    Layout.fillWidth: true
                                    onClicked: if (solarCtrl) solarCtrl.spawnBody(modelData[1])
                                }
                            }
                        }
                    }

                    // One-Click Curated Experiments
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            text: "EXPERIMENTS (REBOUND IAS15)"
                            font.pixelSize: 10
                            font.letterSpacing: 1.2
                            font.weight: Font.DemiBold
                            color: hudRoot.textMuted
                        }
                        Repeater {
                            model: [
                                ["rogue_star", "Rogue Star Flyby", "0.5 M☉ star sweeps past the outer planets"],
                                ["double_sun", "Double Sun Mass (2× M☉)", "Planets dive into eccentric inner ellipses"],
                                ["binary_sun", "Binary Sun System", "0.6 M☉ companion star injected at 4.2 AU"],
                                ["hohmann_mars", "Earth → Mars Hohmann", "Live transfer burn toward Mars orbit"],
                                ["jupiter_migration", "Jupiter Inward Migration", "Slow Jupiter 25% to perturb inner system"],
                            ]
                            delegate: Rectangle {
                                id: expCard
                                required property var modelData
                                Layout.fillWidth: true
                                implicitHeight: 46
                                radius: 7
                                property bool isCur: solarCtrl && solarCtrl.activeExperiment === modelData[0]
                                color: isCur ? "#2cfbbf24" : (expMouse.containsMouse ? "#24a78bfa" : "#151026")
                                border.width: 1
                                border.color: isCur ? hudRoot.amberCol : hudRoot.borderCol

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 7
                                    spacing: 1
                                    Text {
                                        text: expCard.modelData[1]
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                        color: hudRoot.textPrimary
                                    }
                                    Text {
                                        text: expCard.modelData[2]
                                        font.pixelSize: 10
                                        color: hudRoot.textMuted
                                        elide: Text.ElideRight
                                        Layout.fillWidth: true
                                    }
                                }
                                MouseArea {
                                    id: expMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (solarCtrl) solarCtrl.runExperiment(expCard.modelData[0])
                                }
                            }
                        }
                    }
                }
            }
        }

        // Collapsed expand button
        MouseArea {
            anchors.fill: parent
            visible: !hudRoot.inspectorOpen
            cursorShape: Qt.PointingHandCursor
            onClicked: hudRoot.inspectorOpen = true
            Text {
                anchors.centerIn: parent
                text: "‹"
                font.pixelSize: 16
                color: hudRoot.textPrimary
            }
        }
    }

    // =========================================================================
    // BOTTOM TRANSPORT & TIMELINE BAR (Rewind, Pause/Play, Fast-Forward, Date Jump)
    // =========================================================================
    Rectangle {
        id: transportBar
        anchors.bottom: parent.bottom
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottomMargin: 12
        height: 48
        width: Math.min(parent.width - 24, transportRow.implicitWidth + 28)
        radius: 12
        color: hudRoot.glassBg
        border.width: 1
        border.color: hudRoot.borderCol

        RowLayout {
            id: transportRow
            anchors.centerIn: parent
            spacing: 6

            PillButton {
                label: "«"
                implicitWidth: 30
                onClicked: if (solarCtrl) solarCtrl.nudgeRate(-1)
            }
            PillButton {
                label: "◀ Rev"
                active: solarCtrl && !solarCtrl.isPaused && solarCtrl.signedRate < 0
                activeColor: "#f472b6"
                onClicked: if (solarCtrl) solarCtrl.reverseDirection()
            }
            PillButton {
                label: (solarCtrl && solarCtrl.isPaused) ? "▶ Play" : "❚❚ Pause"
                active: solarCtrl && !solarCtrl.isPaused
                implicitWidth: 74
                onClicked: if (solarCtrl) solarCtrl.togglePlay()
            }
            PillButton {
                label: "»"
                implicitWidth: 30
                onClicked: if (solarCtrl) solarCtrl.nudgeRate(1)
            }

            Rectangle { width: 1; height: 22; color: "#2aa78bfa" }

            // Speed readout pill
            Rectangle {
                implicitHeight: 26
                implicitWidth: 82
                radius: 6
                color: "#151026"
                border.width: 1
                border.color: hudRoot.borderCol
                Text {
                    anchors.centerIn: parent
                    text: solarCtrl ? solarCtrl.rateText : "LIVE 1×"
                    font.family: "Consolas, Space Mono, monospace"
                    font.pixelSize: 11
                    color: (solarCtrl && solarCtrl.signedRate < 0 && !solarCtrl.isPaused) ? "#f9a8d4" : hudRoot.cyanCol
                }
            }

            // Quick signed speed presets
            Repeater {
                model: [
                    ["-1y", -31557600],
                    ["-1d", -86400],
                    ["-1h", -3600],
                    ["1×", 1],
                    ["+1h", 3600],
                    ["+1d", 86400],
                    ["+1w", 604800],
                    ["+1y", 31557600],
                ]
                delegate: PillButton {
                    required property var modelData
                    label: modelData[0]
                    implicitHeight: 26
                    active: solarCtrl && !solarCtrl.isPaused && Math.abs(solarCtrl.signedRate - modelData[1]) < Math.max(0.5, Math.abs(modelData[1]) * 0.05)
                    activeColor: modelData[1] < 0 ? "#f472b6" : hudRoot.accentCol
                    onClicked: {
                        if (!solarCtrl) return
                        if (modelData[1] === 1)
                            solarCtrl.snapNow()
                        else
                            solarCtrl.setRate(modelData[1])
                    }
                }
            }

            Rectangle { width: 1; height: 22; color: "#2aa78bfa" }

            PillButton {
                label: "Jump Date"
                active: hudRoot.datePickerOpen
                onClicked: hudRoot.datePickerOpen = !hudRoot.datePickerOpen
            }
        }
    }

    // Date/Time Jump Popover (1550-2650 DE440s instant jump!)
    Rectangle {
        id: datePopover
        visible: hudRoot.datePickerOpen
        anchors.bottom: transportBar.top
        anchors.horizontalCenter: transportBar.horizontalCenter
        anchors.bottomMargin: 8
        width: 340
        implicitHeight: popCol.implicitHeight + 20
        radius: 10
        color: "#e60e0a1c"
        border.width: 1
        border.color: hudRoot.accentCol

        ColumnLayout {
            id: popCol
            anchors.fill: parent
            anchors.margins: 10
            spacing: 8

            Text {
                text: "JUMP TO DATE (JPL DE440s · 1550–2650 UTC)"
                font.pixelSize: 10
                font.letterSpacing: 1.1
                font.weight: Font.DemiBold
                color: hudRoot.textMuted
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                TextField {
                    id: dateInput
                    Layout.fillWidth: true
                    implicitHeight: 30
                    placeholderText: "YYYY-MM-DD HH:MM (e.g. 1969-07-20 20:17)"
                    placeholderTextColor: "#756e96"
                    color: hudRoot.textPrimary
                    font.family: "Consolas, monospace"
                    font.pixelSize: 11
                    background: Rectangle {
                        radius: 6
                        color: "#151026"
                        border.width: 1
                        border.color: dateInput.activeFocus ? hudRoot.accentCol : hudRoot.borderCol
                    }
                    onAccepted: {
                        if (solarCtrl) solarCtrl.jumpToIsoDate(text)
                        hudRoot.datePickerOpen = false
                    }
                }
                PillButton {
                    label: "Go"
                    active: true
                    onClicked: {
                        if (solarCtrl) solarCtrl.jumpToIsoDate(dateInput.text)
                        hudRoot.datePickerOpen = false
                    }
                }
            }
            GridLayout {
                Layout.fillWidth: true
                columns: 2
                rowSpacing: 4
                columnSpacing: 4
                Repeater {
                    model: [
                        ["Live Now", "NOW"],
                        ["Apollo 11 (1969)", "1969-07-20 20:17:40"],
                        ["Voyager 2 Neptune (1989)", "1989-08-25 03:56:00"],
                        ["Apophis Pass (2029)", "2029-04-13 21:46:00"],
                    ]
                    delegate: PillButton {
                        required property var modelData
                        label: modelData[0]
                        Layout.fillWidth: true
                        onClicked: {
                            if (!solarCtrl) return
                            if (modelData[1] === "NOW")
                                solarCtrl.snapNow()
                            else
                                solarCtrl.jumpToIsoDate(modelData[1])
                            hudRoot.datePickerOpen = false
                        }
                    }
                }
            }
        }
    }

    // Subtle bottom-right FPS + background download progress badge
    Rectangle {
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        anchors.margins: 12
        implicitHeight: 24
        implicitWidth: statRow.implicitWidth + 16
        radius: 6
        color: "#aa0e0a1c"
        border.width: 1
        border.color: "#28a78bfa"

        Row {
            id: statRow
            anchors.centerIn: parent
            spacing: 8
            Text {
                visible: !!(solarCtrl && solarCtrl.statusNote)
                text: solarCtrl ? solarCtrl.statusNote : ""
                font.pixelSize: 10
                color: hudRoot.cyanCol
            }
            Text {
                text: (solarCtrl ? solarCtrl.fps : 60) + " FPS"
                font.family: "Consolas, monospace"
                font.pixelSize: 10
                color: hudRoot.textMuted
            }
        }
    }
}
