import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: hud
    anchors.fill: parent

    property bool leftOpen: true
    property bool apiDrawerOpen: false
    property bool sessionsOpen: false

    readonly property color glassBg: "#cc0b101b"
    readonly property color glassPanel: "#d90d1320"
    readonly property color glassBorder: "#26ffffff"
    readonly property color accent: "#5CE1E6"
    readonly property color textPrimary: "#f2f6ff"
    readonly property color textMuted: "#8d9bb5"

    // =========================================================================
    // TOP BAR
    // =========================================================================
    Rectangle {
        id: topBar
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 14
        height: 44
        radius: 12
        color: hud.glassBg
        border.width: 1
        border.color: hud.glassBorder

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 10
            anchors.rightMargin: 10
            spacing: 8

            // Back to Solar System
            Rectangle {
                Layout.preferredHeight: 28
                Layout.preferredWidth: backRow.implicitWidth + 16
                radius: 8
                color: backMa.containsMouse ? "#285CE1E6" : "#16ffffff"
                border.width: 1
                border.color: "#335CE1E6"
                Row {
                    id: backRow
                    anchors.centerIn: parent
                    spacing: 5
                    Text { text: "←"; color: hud.accent; font.pixelSize: 12; font.bold: true }
                    Text { text: "Solar System"; color: hud.textPrimary; font.pixelSize: 12; font.weight: Font.Medium }
                }
                MouseArea {
                    id: backMa
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: earthCtrl.backToSolar()
                }
            }

            // Mode badge (LIVE vs DVR REPLAY)
            Rectangle {
                Layout.preferredHeight: 24
                Layout.preferredWidth: modeRow.implicitWidth + 16
                radius: 12
                color: earthCtrl.mode === "live" ? "#242ecc71" : "#28ff9f43"
                border.width: 1
                border.color: earthCtrl.mode === "live" ? "#882ecc71" : "#99ff9f43"
                Row {
                    id: modeRow
                    anchors.centerIn: parent
                    spacing: 6
                    Rectangle {
                        width: 7; height: 7; radius: 4
                        anchors.verticalCenter: parent.verticalCenter
                        color: earthCtrl.mode === "live" ? "#2ecc71" : "#ff9f43"
                    }
                    Text {
                        text: earthCtrl.mode === "live" ? "EARTH · LIVE" : ("DVR REPLAY · " + earthCtrl.dvrRateLabel)
                        color: hud.textPrimary
                        font.pixelSize: 11
                        font.bold: true
                    }
                }
            }

            // Live UTC clock
            Text {
                text: earthCtrl.utcText
                color: hud.textMuted
                font.family: "Consolas"
                font.pixelSize: 12
            }

            Item { Layout.fillWidth: true }

            // Basemap switcher: Satellite | Dark | Streets
            Rectangle {
                height: 28
                width: baseRow.implicitWidth + 6
                radius: 8
                color: "#14ffffff"
                border.width: 1
                border.color: hud.glassBorder
                Row {
                    id: baseRow
                    anchors.centerIn: parent
                    spacing: 2
                    Repeater {
                        model: [
                            { id: "satellite", label: "Satellite" },
                            { id: "dark", label: "Dark" },
                            { id: "streets", label: "Streets" }
                        ]
                        delegate: Rectangle {
                            height: 22
                            width: bmTxt.implicitWidth + 14
                            radius: 6
                            color: earthCtrl.basemap === modelData.id ? "#355CE1E6" : "transparent"
                            Text {
                                id: bmTxt
                                anchors.centerIn: parent
                                text: modelData.label
                                color: earthCtrl.basemap === modelData.id ? hud.textPrimary : hud.textMuted
                                font.pixelSize: 11
                                font.weight: earthCtrl.basemap === modelData.id ? Font.DemiBold : Font.Normal
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: earthCtrl.setBasemap(modelData.id)
                            }
                        }
                    }
                }
            }

            // Clouds, Grid, 3D Buildings & Watch Zone quick toggles
            Rectangle {
                Layout.preferredHeight: 26; Layout.preferredWidth: cldTxt.implicitWidth + 14; radius: 7
                color: earthCtrl.showClouds ? "#285CE1E6" : "#10ffffff"
                border.width: 1; border.color: earthCtrl.showClouds ? "#555CE1E6" : hud.glassBorder
                Text { id: cldTxt; anchors.centerIn: parent; text: "Clouds"; color: earthCtrl.showClouds ? hud.textPrimary : hud.textMuted; font.pixelSize: 11 }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.toggleClouds() }
            }
            Rectangle {
                Layout.preferredHeight: 26; Layout.preferredWidth: radTxt.implicitWidth + 14; radius: 7
                color: earthCtrl.showRadar ? "#2894E2D5" : "#10ffffff"
                border.width: 1; border.color: earthCtrl.showRadar ? "#6694E2D5" : hud.glassBorder
                Text { id: radTxt; anchors.centerIn: parent; text: "Radar"; color: earthCtrl.showRadar ? "#94E2D5" : hud.textMuted; font.pixelSize: 11 }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.toggleRadar() }
            }
            Rectangle {
                Layout.preferredHeight: 26; Layout.preferredWidth: bldTxt.implicitWidth + 14; radius: 7
                color: earthCtrl.showBuildings ? "#285CE1E6" : "#10ffffff"
                border.width: 1; border.color: earthCtrl.showBuildings ? "#555CE1E6" : hud.glassBorder
                Text {
                    id: bldTxt
                    anchors.centerIn: parent
                    text: earthCtrl.buildingCount > 0 ? ("3D · " + earthCtrl.buildingCount) : "3D"
                    color: earthCtrl.showBuildings ? hud.textPrimary : hud.textMuted
                    font.pixelSize: 11
                }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.toggleBuildings() }
            }
            Rectangle {
                Layout.preferredHeight: 26; Layout.preferredWidth: grdTxt.implicitWidth + 14; radius: 7
                color: earthCtrl.showGrid ? "#285CE1E6" : "#10ffffff"
                border.width: 1; border.color: earthCtrl.showGrid ? "#555CE1E6" : hud.glassBorder
                Text { id: grdTxt; anchors.centerIn: parent; text: "Grid"; color: earthCtrl.showGrid ? hud.textPrimary : hud.textMuted; font.pixelSize: 11 }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.toggleGrid() }
            }
            Rectangle {
                Layout.preferredHeight: 26; Layout.preferredWidth: wzTxt.implicitWidth + 14; radius: 7
                color: earthCtrl.watchZones.length > 0 ? "#28FF9F43" : "#10ffffff"
                border.width: 1; border.color: earthCtrl.watchZones.length > 0 ? "#88FF9F43" : hud.glassBorder
                Text {
                    id: wzTxt
                    anchors.centerIn: parent
                    text: "+ Watch" + (earthCtrl.watchZones.length > 0 ? (" (" + earthCtrl.watchZones.length + ")") : "")
                    color: earthCtrl.watchZones.length > 0 ? "#FF9F43" : hud.textMuted
                    font.pixelSize: 11
                }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.addWatchZoneHere() }
            }

            // API Cache & Budget pill
            Rectangle {
                Layout.preferredHeight: 26
                Layout.preferredWidth: apiTxt.implicitWidth + 16
                radius: 7
                color: hud.apiDrawerOpen ? "#2a89B4FA" : "#14ffffff"
                border.width: 1; border.color: hud.apiDrawerOpen ? "#7789B4FA" : hud.glassBorder
                Text {
                    id: apiTxt
                    anchors.centerIn: parent
                    text: earthCtrl.apiSummary
                    color: "#a6e3a1"
                    font.pixelSize: 11
                    font.family: "Consolas"
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: hud.apiDrawerOpen = !hud.apiDrawerOpen
                }
            }

            // DVR Telemetry Record button
            Rectangle {
                Layout.preferredHeight: 28
                Layout.preferredWidth: dvrRecRow.implicitWidth + 16
                radius: 8
                color: earthCtrl.dvrRecording ? "#44ff4757" : "#18ffffff"
                border.width: 1; border.color: earthCtrl.dvrRecording ? "#ff4757" : hud.glassBorder
                Row {
                    id: dvrRecRow
                    anchors.centerIn: parent
                    spacing: 5
                    Rectangle {
                        width: 7; height: 7; radius: 4; anchors.verticalCenter: parent.verticalCenter
                        color: earthCtrl.dvrRecording ? "#ff4757" : "#8d9bb5"
                    }
                    Text {
                        text: earthCtrl.dvrRecording ? "REC DVR" : "DVR"
                        color: hud.textPrimary
                        font.pixelSize: 11
                        font.bold: earthCtrl.dvrRecording
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: earthCtrl.toggleDvrRecord()
                }
            }

            // ffmpeg MP4 Record button
            Rectangle {
                visible: earthCtrl.ffmpegAvailable
                Layout.preferredHeight: 28
                Layout.preferredWidth: mp4RecRow.implicitWidth + 16
                radius: 8
                color: earthCtrl.mp4Recording ? "#55ff4757" : "#18ffffff"
                border.width: 1; border.color: earthCtrl.mp4Recording ? "#ff4757" : hud.glassBorder
                Row {
                    id: mp4RecRow
                    anchors.centerIn: parent
                    spacing: 5
                    Rectangle {
                        width: 7; height: 7; radius: 4; anchors.verticalCenter: parent.verticalCenter
                        color: earthCtrl.mp4Recording ? "#ff4757" : "#f9e2af"
                    }
                    Text {
                        text: earthCtrl.mp4Recording ? ("MP4 " + earthCtrl.mp4Elapsed) : "MP4"
                        color: hud.textPrimary
                        font.pixelSize: 11
                        font.bold: earthCtrl.mp4Recording
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: earthCtrl.toggleMp4Record()
                }
            }

            // FPS pill
            Text {
                text: earthCtrl.fps + " FPS"
                color: hud.textMuted
                font.family: "Consolas"
                font.pixelSize: 11
            }
        }
    }

    // =========================================================================
    // LEFT PANEL: FLY-TO SEARCH & REAL TELEMETRY LAYERS
    // =========================================================================
    Rectangle {
        id: leftPanel
        anchors.top: topBar.bottom
        anchors.left: parent.left
        anchors.topMargin: 10
        anchors.leftMargin: 14
        width: hud.leftOpen ? 264 : 38
        height: hud.leftOpen ? Math.min(parent.height - 154, 520) : 38
        radius: 12
        color: hud.glassPanel
        border.width: 1
        border.color: hud.glassBorder
        clip: true

        Behavior on width { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 10
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Text {
                    visible: hud.leftOpen
                    text: "EARTH TELEMETRY"
                    color: hud.textMuted
                    font.pixelSize: 10
                    font.bold: true
                    font.letterSpacing: 1.1
                    Layout.fillWidth: true
                }
                Rectangle {
                    width: 22; height: 22; radius: 6
                    color: "#18ffffff"
                    Text {
                        anchors.centerIn: parent
                        text: hud.leftOpen ? "‹" : "›"
                        color: hud.textPrimary
                        font.pixelSize: 14
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: hud.leftOpen = !hud.leftOpen
                    }
                }
            }

            // Search / Fly-To input
            Rectangle {
                visible: hud.leftOpen
                Layout.fillWidth: true
                Layout.preferredHeight: 30
                radius: 8
                color: "#14ffffff"
                border.width: 1
                border.color: searchInput.activeFocus ? hud.accent : hud.glassBorder
                clip: true

                Timer {
                    id: searchDebounce
                    interval: 280
                    repeat: false
                    onTriggered: earthCtrl.searchPlaces(searchInput.text)
                }

                TextInput {
                    id: searchInput
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 28
                    verticalAlignment: TextInput.AlignVCenter
                    color: hud.textPrimary
                    font.pixelSize: 12
                    selectByMouse: true
                    clip: true
                    onTextChanged: searchDebounce.restart()
                    onAccepted: {
                        searchDebounce.stop()
                        earthCtrl.submitSearch(text)
                    }
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.left: parent.left
                    anchors.leftMargin: 10
                    anchors.right: parent.right
                    anchors.rightMargin: 28
                    elide: Text.ElideRight
                    text: "Fly to city, address, or lat, lon..."
                    color: "#6b7894"
                    font.pixelSize: 12
                    visible: searchInput.text.length === 0
                }
                Rectangle {
                    visible: searchInput.text.length > 0
                    anchors.right: parent.right
                    anchors.rightMargin: 5
                    anchors.verticalCenter: parent.verticalCenter
                    width: 18; height: 18; radius: 9
                    color: clrMa.containsMouse ? "#28ffffff" : "transparent"
                    Text {
                        anchors.centerIn: parent
                        text: "×"
                        color: hud.textMuted
                        font.pixelSize: 13
                    }
                    MouseArea {
                        id: clrMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            searchInput.text = ""
                            searchDebounce.stop()
                            earthCtrl.searchPlaces("")
                        }
                    }
                }
            }

            // Quick Fly-To chips (ISS + top search matches)
            Flow {
                visible: hud.leftOpen
                Layout.fillWidth: true
                spacing: 5

                Rectangle {
                    height: 22; width: issChipTxt.implicitWidth + 14; radius: 6
                    color: "#225CE1E6"; border.width: 1; border.color: "#555CE1E6"
                    Text { id: issChipTxt; anchors.centerIn: parent; text: "Track ISS"; color: hud.accent; font.pixelSize: 10; font.bold: true }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.flyToIss() }
                }

                Repeater {
                    model: earthCtrl.searchResults.slice(0, 5)
                    delegate: Rectangle {
                        height: 22; width: plTxt.implicitWidth + 12; radius: 6
                        color: plMa.containsMouse ? "#28ffffff" : "#12ffffff"
                        border.width: 1; border.color: hud.glassBorder
                        Text { id: plTxt; anchors.centerIn: parent; text: modelData.name; color: hud.textPrimary; font.pixelSize: 10 }
                        MouseArea {
                            id: plMa
                            anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: earthCtrl.flyTo(modelData.lat, modelData.lon, modelData.alt_km)
                        }
                    }
                }
            }

            Rectangle { visible: hud.leftOpen; Layout.fillWidth: true; height: 1; color: "#1affffff" }

            // Real Feed Layers
            RowLayout {
                visible: hud.leftOpen
                Layout.fillWidth: true
                Text {
                    text: "REAL FEEDS (" + earthCtrl.entityCount + ")"
                    color: hud.textMuted; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.0
                    Layout.fillWidth: true
                }
                Text {
                    text: "Refresh"
                    color: hud.accent; font.pixelSize: 10
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.forceRefreshFeeds() }
                }
            }

            ListView {
                visible: hud.leftOpen
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 5
                model: earthCtrl.layersModel
                delegate: Rectangle {
                    width: ListView.view.width
                    height: 36
                    radius: 8
                    color: modelData.enabled ? "#1cffffff" : "#0bffffff"
                    border.width: 1
                    border.color: modelData.enabled ? "#38ffffff" : "#14ffffff"

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 9
                        anchors.rightMargin: 9
                        spacing: 8

                        Rectangle {
                            width: 9; height: 9; radius: 5
                            color: modelData.enabled ? modelData.color : "#455066"
                        }
                        Column {
                            Layout.fillWidth: true
                            spacing: 1
                            Text {
                                text: modelData.label
                                color: modelData.enabled ? hud.textPrimary : hud.textMuted
                                font.pixelSize: 12
                                font.weight: modelData.enabled ? Font.Medium : Font.Normal
                            }
                            Text {
                                text: modelData.source + " · " + modelData.status
                                color: "#6e7c96"
                                font.pixelSize: 9
                            }
                        }
                        Text {
                            text: modelData.count > 0 ? String(modelData.count) : "—"
                            color: modelData.enabled ? hud.textPrimary : hud.textMuted
                            font.family: "Consolas"
                            font.pixelSize: 11
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: earthCtrl.toggleLayer(modelData.id)
                    }
                }
            }
        }
    }

    // =========================================================================
    // API CACHE & BUDGET DRAWER (top-right dropdown)
    // =========================================================================
    Rectangle {
        visible: hud.apiDrawerOpen
        anchors.top: topBar.bottom
        anchors.right: parent.right
        anchors.topMargin: 10
        anchors.rightMargin: 14
        width: 320
        height: Math.min(300, 68 + earthCtrl.apiProviders.length * 30)
        radius: 12
        color: hud.glassPanel
        border.width: 1
        border.color: "#4489B4FA"
        z: 120

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                Text { text: "SQLITE CACHE & API BUDGET"; color: "#89B4FA"; font.pixelSize: 10; font.bold: true; Layout.fillWidth: true }
                Text {
                    text: "✕"; color: hud.textMuted; font.pixelSize: 12
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: hud.apiDrawerOpen = false }
                }
            }

            Repeater {
                model: earthCtrl.apiProviders
                delegate: RowLayout {
                    Layout.fillWidth: true
                    Text { text: modelData.provider; color: hud.textPrimary; font.pixelSize: 11; Layout.fillWidth: true }
                    Text { text: modelData.requests + "/" + modelData.limit + " req"; color: "#f9e2af"; font.family: "Consolas"; font.pixelSize: 10 }
                    Text { text: modelData.cacheHits + " hit"; color: "#a6e3a1"; font.family: "Consolas"; font.pixelSize: 10 }
                    Text { text: modelData.status; color: hud.textMuted; font.pixelSize: 10 }
                }
            }

            Text {
                visible: earthCtrl.apiProviders.length === 0
                text: "No API calls made yet today — zero waste."
                color: hud.textMuted
                font.pixelSize: 11
            }
        }
    }

    // =========================================================================
    // LIVE WATCH ZONE ALERTS BANNER (top-center under top bar)
    // =========================================================================
    Rectangle {
        visible: earthCtrl.watchAlerts.length > 0
        anchors.top: topBar.bottom
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.topMargin: 8
        height: 28
        width: alertRow.implicitWidth + 24
        radius: 14
        color: "#dd1b130a"
        border.width: 1
        border.color: "#aaFF9F43"
        z: 110

        Row {
            id: alertRow
            anchors.centerIn: parent
            spacing: 8
            Rectangle { width: 7; height: 7; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: "#FF9F43" }
            Text {
                text: "WATCH ALERT · " + (earthCtrl.watchAlerts.length > 0 ? earthCtrl.watchAlerts[0].summary : "")
                color: "#ffd9a8"
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
        }
    }

    // =========================================================================
    // RIGHT INSPECTOR CARD (when entity clicked — includes LIVE CAMERA VIEW!)
    // =========================================================================
    Rectangle {
        visible: earthCtrl.selectedId !== ""
        anchors.top: hud.apiDrawerOpen ? topBar.bottom : topBar.bottom
        anchors.right: parent.right
        anchors.topMargin: hud.apiDrawerOpen ? 260 : 10
        anchors.rightMargin: 14
        width: (earthCtrl.selectedInfo.imageUrl || "") !== "" ? 320 : 270
        height: inspCol.implicitHeight + 24
        radius: 12
        color: hud.glassPanel
        border.width: 1
        border.color: earthCtrl.selectedInfo.color ? earthCtrl.selectedInfo.color : hud.glassBorder

        ColumnLayout {
            id: inspCol
            anchors.fill: parent
            anchors.margins: 12
            spacing: 7

            RowLayout {
                Layout.fillWidth: true
                Rectangle {
                    width: 10; height: 10; radius: 5
                    color: earthCtrl.selectedInfo.color || hud.accent
                }
                Text {
                    text: earthCtrl.selectedInfo.name || ""
                    color: hud.textPrimary
                    font.pixelSize: 13
                    font.bold: true
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
                Text {
                    text: "✕"; color: hud.textMuted; font.pixelSize: 12
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: earthCtrl.selectEntity("") }
                }
            }

            // Live auto-refreshing public camera viewport
            Rectangle {
                visible: (earthCtrl.selectedInfo.imageUrl || "") !== ""
                Layout.fillWidth: true
                Layout.preferredHeight: 176
                radius: 8
                color: "#080c14"
                border.width: 1
                border.color: "#44A6E3A1"
                clip: true

                Image {
                    id: camImg
                    anchors.fill: parent
                    fillMode: Image.PreserveAspectCrop
                    cache: false
                    asynchronous: true
                    source: {
                        var u = earthCtrl.selectedInfo.imageUrl || ""
                        if (!u) return ""
                        var sep = u.indexOf("?") >= 0 ? "&" : "?"
                        return u + sep + "_r=" + earthCtrl.camRefreshNonce
                    }
                }
                Rectangle {
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.margins: 6
                    height: 18
                    width: liveCamLbl.implicitWidth + 12
                    radius: 4
                    color: "#cc0a0f18"
                    border.width: 1
                    border.color: "#88A6E3A1"
                    Text {
                        id: liveCamLbl
                        anchors.centerIn: parent
                        text: camImg.status === Image.Loading ? "LOADING FEED..." : "● LIVE PUBLIC CAM"
                        color: "#A6E3A1"
                        font.pixelSize: 9
                        font.bold: true
                    }
                }
            }

            GridLayout {
                columns: 2
                Layout.fillWidth: true
                rowSpacing: 4
                columnSpacing: 8
                Text { text: "Position"; color: hud.textMuted; font.pixelSize: 11 }
                Text { text: (earthCtrl.selectedInfo.lat || "") + ", " + (earthCtrl.selectedInfo.lon || ""); color: hud.textPrimary; font.family: "Consolas"; font.pixelSize: 11 }
                Text { text: "Altitude"; color: hud.textMuted; font.pixelSize: 11 }
                Text { text: earthCtrl.selectedInfo.alt || "—"; color: hud.textPrimary; font.family: "Consolas"; font.pixelSize: 11 }
                Text { text: "Speed / Hdg"; color: hud.textMuted; font.pixelSize: 11 }
                Text { text: (earthCtrl.selectedInfo.speed || "—") + " · " + (earthCtrl.selectedInfo.heading || "—"); color: hud.textPrimary; font.family: "Consolas"; font.pixelSize: 11 }
                Text { text: "Source"; color: hud.textMuted; font.pixelSize: 11 }
                Text { text: earthCtrl.selectedInfo.source || "—"; color: hud.accent; font.pixelSize: 11 }
            }

            Text {
                visible: (earthCtrl.selectedInfo.meta || "") !== ""
                text: earthCtrl.selectedInfo.meta || ""
                color: hud.textMuted
                font.pixelSize: 10
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }

            Rectangle {
                Layout.fillWidth: true
                height: 28
                radius: 7
                color: earthCtrl.followingId === earthCtrl.selectedId ? "#385CE1E6" : "#18ffffff"
                border.width: 1
                border.color: earthCtrl.followingId === earthCtrl.selectedId ? hud.accent : hud.glassBorder
                Text {
                    anchors.centerIn: parent
                    text: earthCtrl.followingId === earthCtrl.selectedId ? "Following Camera (Click to Release)" : "Follow Target"
                    color: hud.textPrimary
                    font.pixelSize: 11
                    font.weight: Font.Medium
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: earthCtrl.toggleFollowSelected()
                }
            }
        }
    }

    // =========================================================================
    // BOTTOM TRANSPORT & DVR TIMELINE BAR
    // =========================================================================
    Rectangle {
        id: bottomBar
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: 14
        height: 54
        radius: 12
        color: hud.glassBg
        border.width: 1
        border.color: hud.glassBorder

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 12
            spacing: 10

            // DVR Sessions picker button
            Rectangle {
                height: 30; width: sessTxt.implicitWidth + 16; radius: 8
                color: hud.sessionsOpen ? "#2aFF9F43" : "#16ffffff"
                border.width: 1; border.color: earthCtrl.dvrSessions.length > 0 ? "#55FF9F43" : hud.glassBorder
                Text {
                    id: sessTxt
                    anchors.centerIn: parent
                    text: "DVR (" + earthCtrl.dvrSessions.length + ")"
                    color: hud.textPrimary
                    font.pixelSize: 11
                    font.weight: Font.Medium
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: hud.sessionsOpen = !hud.sessionsOpen
                }
            }

            // Rewind / Pause / Play / FF buttons
            Row {
                spacing: 4
                Repeater {
                    model: [
                        { label: "-30x", rate: -30.0 },
                        { label: "-5x", rate: -5.0 },
                        { label: "-1x", rate: -1.0 },
                        { label: "||", rate: 0.0 },
                        { label: "1x", rate: 1.0 },
                        { label: "5x", rate: 5.0 },
                        { label: "30x", rate: 30.0 }
                    ]
                    delegate: Rectangle {
                        height: 28; width: spTxt.implicitWidth + 12; radius: 6
                        property bool active: earthCtrl.mode === "dvr" && Math.abs(earthCtrl.dvrRate - modelData.rate) < 0.01
                        color: active ? "#38FF9F43" : "#14ffffff"
                        border.width: 1; border.color: active ? "#FF9F43" : hud.glassBorder
                        Text {
                            id: spTxt
                            anchors.centerIn: parent
                            text: modelData.label
                            color: active ? "#fff" : hud.textMuted
                            font.pixelSize: 11
                            font.family: "Consolas"
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: earthCtrl.setDvrRate(modelData.rate)
                        }
                    }
                }
            }

            // Interactive DVR timeline scrubber
            Item {
                Layout.fillWidth: true
                height: 28

                Rectangle {
                    id: scrubTrack
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width
                    height: 5
                    radius: 3
                    color: "#22ffffff"

                    Rectangle {
                        width: parent.width * earthCtrl.dvrProgress
                        height: parent.height
                        radius: 3
                        color: earthCtrl.mode === "live" ? "#2ecc71" : "#ff9f43"
                    }
                }
                Rectangle {
                    width: 12; height: 12; radius: 6
                    anchors.verticalCenter: scrubTrack.verticalCenter
                    x: Math.max(0, Math.min(scrubTrack.width - width, scrubTrack.width * earthCtrl.dvrProgress - width * 0.5))
                    color: "#ffffff"
                    visible: earthCtrl.mode === "dvr"
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onPressed: function(m) { earthCtrl.scrubDvr(m.x / Math.max(1, width)) }
                    onPositionChanged: function(m) { if (pressed) earthCtrl.scrubDvr(m.x / Math.max(1, width)) }
                }
            }

            // LIVE NOW button
            Rectangle {
                height: 28; width: liveTxt.implicitWidth + 16; radius: 8
                color: earthCtrl.mode === "live" ? "#2e2ecc71" : "#18ffffff"
                border.width: 1; border.color: earthCtrl.mode === "live" ? "#2ecc71" : hud.glassBorder
                Text {
                    id: liveTxt
                    anchors.centerIn: parent
                    text: "LIVE NOW"
                    color: hud.textPrimary
                    font.pixelSize: 11
                    font.bold: true
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: earthCtrl.returnToLive()
                }
            }

            // Altitude & tile telemetry
            Column {
                spacing: 1
                Text {
                    text: Math.round(earthCtrl.camAltKm) + " km · " + earthCtrl.camLat.toFixed(1) + "°, " + earthCtrl.camLon.toFixed(1) + "°"
                    color: hud.textPrimary
                    font.family: "Consolas"
                    font.pixelSize: 10
                    horizontalAlignment: Text.AlignRight
                }
                Text {
                    text: earthCtrl.tileInfo
                    color: hud.textMuted
                    font.pixelSize: 9
                    horizontalAlignment: Text.AlignRight
                }
            }
        }
    }

    // DVR Session Picker Popover (above bottom-left DVR button)
    Rectangle {
        visible: hud.sessionsOpen
        anchors.bottom: bottomBar.top
        anchors.left: parent.left
        anchors.bottomMargin: 8
        anchors.leftMargin: 14
        width: 300
        height: Math.min(240, 56 + Math.max(1, earthCtrl.dvrSessions.length) * 34)
        radius: 12
        color: hud.glassPanel
        border.width: 1
        border.color: "#55FF9F43"
        z: 130

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 10
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                Text { text: "RECORDED DVR SESSIONS"; color: "#ff9f43"; font.pixelSize: 10; font.bold: true; Layout.fillWidth: true }
                Text {
                    text: "✕"; color: hud.textMuted; font.pixelSize: 12
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: hud.sessionsOpen = false }
                }
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 4
                model: earthCtrl.dvrSessions
                delegate: Rectangle {
                    width: ListView.view.width
                    height: 30
                    radius: 7
                    color: earthCtrl.dvrSessionId === modelData.id ? "#30FF9F43" : "#12ffffff"
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        Text { text: modelData.name; color: hud.textPrimary; font.pixelSize: 11; Layout.fillWidth: true; elide: Text.ElideRight }
                        Text { text: modelData.frameCount + "f · " + Math.round(modelData.durationSec) + "s"; color: hud.textMuted; font.family: "Consolas"; font.pixelSize: 10 }
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            earthCtrl.enterDvrSession(modelData.id)
                            hud.sessionsOpen = false
                        }
                    }
                }
            }

            Text {
                visible: earthCtrl.dvrSessions.length === 0
                text: "Click 'DVR' in the top bar to record real live telemetry."
                color: hud.textMuted
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
        }
    }
}
