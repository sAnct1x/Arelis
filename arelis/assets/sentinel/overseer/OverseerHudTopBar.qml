import QtQuick
import QtQuick.Controls

Item {
    id: topBar
    objectName: "OverseerPillBar"
    required property var hud
    height: 72

    // One summary piece: borderless text, a dot separator before all but the first.
    component Piece: Text {
        property int index: 0
        property string body: ""
        color: "#cdb2f7"
        font.family: topBar.hud.titleFamily
        font.pixelSize: summary.pieceSize
        text: (index === 0 ? "" : "·  ") + body
        onTextChanged: summary.refit()
    }

    Column {
        id: titleColumn
        objectName: "OverseerTitle"
        anchors.left: parent.left
        anchors.top: parent.top
        spacing: 2
        Text {
            text: "Sentinels"
            color: "#e8dcfb"
            font.family: topBar.hud.titleMediumFamily
            font.pixelSize: 28
            font.weight: Font.Medium
        }
        // Summary line: borderless text pieces in #cdb2f7.
        Row {
            id: summary
            objectName: "OverseerSummary"
            readonly property real room: coreButton.x - 24
            readonly property var pieces: [unitsPiece, fetchPiece, threatsPiece, defendersPiece,
                                           warrantsPiece, lastEventPiece, healthPiece]
            property int pieceSize: 14
            property var pieceWidths: [0, 0, 0, 0, 0, 0, 0]
            TextMetrics { id: summaryMetrics }
            function refit() {
                var size
                for (size = topBar.hud.summaryBaseSize; size >= topBar.hud.summaryMinSize; size--) {
                    var ws = []
                    var total = 0
                    for (var k = 0; k < pieces.length; k++) {
                        summaryMetrics.font.family = pieces[k].font.family
                        summaryMetrics.font.pixelSize = size
                        summaryMetrics.text = pieces[k].text
                        ws[k] = summaryMetrics.width
                        total += ws[k] + (k ? spacing : 0)
                    }
                    if (total <= room || size === topBar.hud.summaryMinSize) {
                        pieceWidths = ws
                        if (pieceSize !== size)
                            pieceSize = size
                        return
                    }
                }
            }
            function fits(i) {
                var w = 0
                for (var k = 0; k <= i; k++)
                    w += pieceWidths[k] + (k ? spacing : 0)
                return w <= room
            }
            spacing: 6
            onRoomChanged: refit()
            Component.onCompleted: refit()
            Connections {
                target: topBar.hud
                function onPillsChanged() { summary.refit() }
                function onStatusLineChanged() { summary.refit() }
                function onSummaryBaseSizeChanged() { summary.refit() }
                function onTitleFamilyChanged() { summary.refit() }
            }
            Accessible.role: Accessible.StaticText
            Accessible.name: "Summary"
            Accessible.description: topBar.hud.summaryText()
            HoverHandler { id: summaryHover }
            ToolTip.text: topBar.hud.summaryText()
            ToolTip.visible: summaryHover.hovered && !warrantsHover.hovered && !lastEventHover.hovered
            ToolTip.delay: 400

            Piece {
                id: unitsPiece
                objectName: "OverseerStrip_units"
                index: 0
                visible: summary.fits(0)
                body: topBar.hud.stripCount("units") + " units"
                Accessible.role: Accessible.StaticText
                Accessible.name: "Units by caste: " + topBar.hud.stripCount("units") + " total. " + topBar.hud.casteCountsText()
            }
            Piece {
                id: fetchPiece
                objectName: "OverseerStrip_fetching"
                index: 1
                visible: summary.fits(1)
                body: topBar.hud.fetchingCount() + " fetching"
            }
            Piece {
                id: threatsPiece
                objectName: "OverseerStrip_threats"
                index: 2
                visible: summary.fits(2)
                body: topBar.hud.threatPiece()
                color: topBar.hud.threatCount() > 0 ? "#ff6b9a" : "#cdb2f7"
                Accessible.role: Accessible.StaticText
                Accessible.name: "Threats: " + topBar.hud.threatValue() + " " + topBar.hud.threatWord()
            }
            Piece {
                id: defendersPiece
                objectName: "OverseerStrip_defenders"
                index: 3
                visible: summary.fits(3)
                body: topBar.hud.stripCount("warden") + " " + topBar.hud.defenderWords()
            }
            Piece {
                id: warrantsPiece
                objectName: "OverseerStrip_warrants"
                index: 4
                visible: summary.fits(4)
                body: topBar.hud.stripCount("warrants") + " warrants"
                Accessible.role: Accessible.StaticText
                Accessible.name: "Warrants: " + topBar.hud.stripCount("warrants")
                Accessible.description: topBar.hud.warrantsTooltip
                HoverHandler { id: warrantsHover }
                ToolTip.text: topBar.hud.warrantsTooltip
                ToolTip.visible: warrantsHover.hovered
                ToolTip.delay: 400
            }
            Piece {
                id: lastEventPiece
                objectName: "OverseerStrip_lastEvent"
                index: 5
                visible: summary.fits(5)
                readonly property var event: topBar.hud.pills ? topBar.hud.pills.lastEvent : null
                body: topBar.hud.lastEventText(event)
                Accessible.role: Accessible.Button
                Accessible.name: "Last event: " + (event ? event.time + " " + event.summary : "None yet")
                Accessible.onPressAction: lastEventArea.open()
                HoverHandler { id: lastEventHover }
                ToolTip.text: topBar.hud.lastEventTip(event)
                ToolTip.visible: lastEventHover.hovered
                ToolTip.delay: 400
                MouseArea {
                    id: lastEventArea
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    function open() {
                        topBar.hud.eventsOpen = true
                        topBar.hud.showLogRow(lastEventPiece.event ? lastEventPiece.event.seq : undefined)
                    }
                    onClicked: open()
                }
            }
            Piece {
                id: healthPiece
                objectName: "OverseerStrip_health"
                index: 6
                visible: summary.fits(6)
                body: topBar.hud.statusLine
            }
        }
    }

    Item {
        id: coreButton
        objectName: "OverseerCoreButton"
        anchors.right: empButton.left
        anchors.rightMargin: 12
        anchors.verticalCenter: empButton.verticalCenter
        width: coreLab.implicitWidth + 16
        height: 28
        z: 5
        Accessible.role: Accessible.Button
        Accessible.name: topBar.hud.coreMode ? "Leave core view" : "Core"
        Accessible.description: "Frame the orb close-up, or return to the overview"
        Accessible.onPressAction: topBar.hud.hudCommand(topBar.hud.coreMode ? "exit_core" : "core_focus", {})
        Text {
            id: coreLab
            anchors.centerIn: parent
            text: "Core"
            color: topBar.hud.coreMode ? "#f4efff" : "#cdb2f7"
            font.pixelSize: 14
            font.weight: topBar.hud.coreMode ? Font.DemiBold : Font.Medium
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: topBar.hud.hudCommand(topBar.hud.coreMode ? "exit_core" : "core_focus", {})
        }
    }

    Rectangle {
        id: empButton
        objectName: "OverseerEmergencyStop"
        // 64 px keeps it clear of the close mote in the window corner.
        anchors.right: parent.right
        anchors.rightMargin: 64
        anchors.top: parent.top
        anchors.topMargin: 4
        width: empLabel.implicitWidth + 20
        height: 30
        radius: 15
        color: "#d68ab8"
        z: 5
        Accessible.role: Accessible.Button
        Accessible.name: "Emergency stop"
        Accessible.onPressAction: topBar.hud.hudCommand("emp_halt", { reason: "Overseer emergency stop" })
        Text {
            id: empLabel
            anchors.centerIn: parent
            text: "Emergency stop"
            color: "#2a0d1e"
            font.pixelSize: 12
            font.weight: Font.DemiBold
        }
        MouseArea {
            anchors.fill: parent
            onClicked: topBar.hud.hudCommand("emp_halt", { reason: "Overseer emergency stop" })
        }
    }

    // Shown only while tokens arrive: the host sets tokRate to 0 one
    // second after the last token, so it never reads "0 tok/s" or
    // freezes on a stalled stream.
    // The string is "38 tok/s" with no period. On the 1028 px header a
    // star in the gap after "8" (the text is overlay, the scene shows
    // through) reads as "38. tok/s". An opaque plate in the scene clear
    // colour covers that gap. QtRendering + no hinting also stops a
    // hinted "8" from leaving its own baseline blob.
    Item {
        id: tokReadoutWrap
        objectName: "OverseerTokRatePlate"
        anchors.right: empButton.right
        anchors.top: empButton.bottom
        anchors.topMargin: 6
        width: tokReadout.implicitWidth + 4
        height: tokReadout.implicitHeight + 2
        visible: topBar.hud.tokRate > 0
        Rectangle {
            anchors.fill: parent
            color: "#010103"
        }
        Text {
            id: tokReadout
            objectName: "OverseerTokRate"
            anchors.centerIn: parent
            text: topBar.hud.tokRate + " tok/s"
            color: "#cdb2f7"
            font.family: topBar.hud.monoFamily
            font.pixelSize: 13
            renderType: Text.QtRendering
            font.hintingPreference: Font.PreferNoHinting
            Accessible.role: Accessible.StaticText
            Accessible.name: "Model speed " + text
        }
    }
}
