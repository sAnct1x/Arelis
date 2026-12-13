import QtQuick
import QtQuick.Controls

Item {
    id: hudRoot
    objectName: "OverseerHud"
    // Fill the view when parented. Isolated tests that need a fixed
    // official size must reset anchors.fill first; leaving it bound can
    // pin the width to the offscreen default (1024 on Windows) and drop
    // the last summary numbers.
    anchors.fill: parent

    property var pills: ({})
    property var swarmRows: []
    property var inspector: ({})
    property var logs: []
    property bool inspectorOpen: true
    property string selectedUnitId: ""
    property bool unitFocused: false
    property bool retireArmed: false
    property string groupBy: "caste"
    property string swarmSearch: ""
    property string logFilter: "all"
    property string logQuery: ""
    property string missionMode: "multi"
    property string missionQuery: ""
    property string statusLine: "hive live · all local · sending out blocked"
    property string commandStatus: ""
    property bool logPaused: false
    property bool logRepeats: true
    // Full-window layout (Christopher, Nov 9 10:28 PM): the scene runs edge to
    // edge under every control. The unit list and the event list are overlay
    // drawers, closed by default, so opening one never resizes the scene.
    property bool drawerOpen: false
    property bool eventsOpen: false
    // Overlays keep a 2 percent margin from the window edge at any size.
    readonly property real marginX: Math.round(width * 0.02)
    readonly property real marginY: Math.round(height * 0.02)

    signal searchEdited(string text)
    signal groupModeChosen(string mode)
    signal headerToggled(string key)
    signal unitChosen(string unitId)
    signal logFilterChosen(string name)
    signal logSearchEdited(string text)
    signal logRepeatsChosen(bool on)
    signal hudCommand(string name, var payload)

    // Palette panel fill #0e0920. The mockup composites this at alpha 0.80
    // over a flattened scene; live View3D punches through any non-opaque
    // fragment (544p list/inspector crops). Opaque designed RGB contains
    // the scene without clipping or hiding unit geometry in the well.
    readonly property color panelFill: "#0e0920"
    // Overlay plate (GAP.md chat-off layout): #140b20 at about 85 percent.
    readonly property color plateFill: Qt.rgba(0x14 / 255, 0x0b / 255, 0x20 / 255, 0.85)
    readonly property color plateEdge: Qt.rgba(0xa4 / 255, 0x73 / 255, 0xf0 / 255, 0.4)

    readonly property string warrantsTooltip: "Evidence receipts in memory (includes up to 120 from earlier runs)"
    readonly property string retaskTipText: "Not available: the hive cannot give one unit a new job."
    readonly property string recallTipText: "Return this unit to patrol."

    function stripCount(key) {
        var value = pills ? pills[key] : undefined
        return (value === undefined || value === null || value === "unavailable") ? "?" : String(value)
    }

    // -1 while the hive has not reported security events.
    function threatCount() {
        var value = pills ? pills.threats : undefined
        return typeof value === "number" ? value : -1
    }

    function threatValue() {
        return threatCount() < 0 ? "?" : String(threatCount())
    }

    function threatWord() {
        var n = threatCount()
        if (n < 0)
            return "Not reported"
        if (n === 0)
            return "All clear"
        return n === 1 ? "threat" : "threats"
    }

    function defenderWords() {
        var engaged = pills && pills.engaged ? pills.engaged.warden : undefined
        var wardens = stripCount("warden") === "1" ? "Warden" : "Wardens"
        return wardens + " patrolling · " + (engaged === undefined ? "?" : engaged) + " engaged"
    }

    function showLogRow(seq) {
        consolePanel.showLogRow(seq)
    }

    readonly property var casteOrder: [
        ["warden", "Warden", "#a78bfa"],
        ["stalker", "Stalker", "#e879f9"],
        ["harvester", "Harvester", "#8fd3ff"],
        ["sanitizer", "Sanitizer", "#f2c56b"],
        ["tripwire", "Tripwire", "#7ee0c8"]
    ]

    function engagedCastes() {
        var engaged = pills && pills.engaged ? pills.engaged : ({})
        var out = []
        for (var i = 0; i < casteOrder.length; i++) {
            var n = engaged[casteOrder[i][0]]
            if (typeof n === "number" && n > 0)
                out.push(casteOrder[i][1] + " " + n)
        }
        return out
    }

    function threatsTip() {
        var castes = engagedCastes()
        return "Threats: " + threatValue() + " " + threatWord() + ". "
            + (castes.length ? "Engaged castes: " + castes.join(", ") : "No castes engaged")
    }

    function unitsTip() {
        var parts = []
        for (var i = 0; i < casteOrder.length; i++)
            parts.push(casteOrder[i][1] + " " + stripCount(casteOrder[i][0]))
        return "Units by caste: " + stripCount("units") + " total. " + parts.join(", ")
    }

    function lastEventTip(event) {
        return "Last event: " + (event ? event.time + " " + event.summary : "none yet")
            + ". Click to show it in the console."
    }

    function titleCase(word) {
        var s = String(word || "")
        return s.length ? s.charAt(0).toUpperCase() + s.slice(1) : s
    }

    function inspectorHeading() {
        if (!inspector || !inspector.unit_id)
            return "Inspector"
        return String(inspector.unit_id)
    }

    function inspectorCasteLabel() {
        var caste = inspector && inspector.caste ? String(inspector.caste) : ""
        return caste.length ? titleCase(caste) : ""
    }

    function inspectorRoleLine() {
        var caste = inspectorCasteLabel()
        var role = inspector && inspector.role ? String(inspector.role) : ""
        if (caste && role)
            return caste + " \u00b7 " + role
        return caste || role
    }

    function inspectorCasteColor() {
        var caste = inspector && inspector.caste ? String(inspector.caste) : ""
        if (caste === "warden") return "#a78bfa"
        if (caste === "stalker") return "#e879f9"
        if (caste === "harvester") return "#8fd3ff"
        if (caste === "sanitizer") return "#f2c56b"
        if (caste === "tripwire") return "#7ee0c8"
        return "#a99bd6"
    }

    function missingFieldsText() {
        var missing = inspector && inspector.missing ? inspector.missing : []
        if (!missing || !missing.length)
            return ""
        var parts = []
        for (var i = 0; i < missing.length; i++)
            parts.push(String(missing[i]))
        if (parts.length === 1)
            return parts[0]
        if (parts.length === 2)
            return parts[0] + ", " + parts[1]
        return parts.slice(0, parts.length - 1).join(", ") + ", " + parts[parts.length - 1]
    }

    function clearRetireArm() {
        retireArmed = false
        retireArmTimer.stop()
    }

    function restartRetireArm() {
        retireArmTimer.restart()
    }

    function openReplayTick(seq) {
        eventsOpen = true
        showLogRow(seq)
    }

    onSelectedUnitIdChanged: clearRetireArm()

    // Header (GAP item 10): overlay text, no plates. "Sentinels" and one
    // summary line that carries every number the old status strip showed.
    // Pieces drop from the right when the line would run into Emergency stop;
    // the tooltip and Accessible description always carry the full line.
    FontLoader {
        id: zenKakuRegular
        source: Qt.resolvedUrl("../../../ui/fonts/ZenKakuGothicNew-Regular.ttf")
    }
    FontLoader {
        id: zenKakuMedium
        source: Qt.resolvedUrl("../../../ui/fonts/ZenKakuGothicNew-Medium.ttf")
    }
    FontLoader {
        id: spaceMonoRegular
        source: Qt.resolvedUrl("../../../ui/fonts/SpaceMono-Regular.ttf")
    }
    readonly property string titleFamily: zenKakuRegular.status === FontLoader.Ready
                                          ? zenKakuRegular.name : "Zen Kaku Gothic New"
    readonly property string titleMediumFamily: zenKakuMedium.status === FontLoader.Ready
                                                ? zenKakuMedium.name : titleFamily
    readonly property string monoFamily: spaceMonoRegular.status === FontLoader.Ready
                                         ? spaceMonoRegular.name : "Space Mono"
    // Starting pixel size for the summary line. The line shrinks as far as
    // summaryMinSize so every number still fits at the official width when
    // the face is wider (Windows software renderer, missing desk face).
    property int summaryBaseSize: 14
    property int summaryMinSize: 12
    // Tokens per second from the local model; 0 while nothing streams.
    property int tokRate: 0
    property bool coreMode: false
    // Replay strip: [seq, t, kind] per event, t in epoch seconds.
    property var replayTicks: []

    onReplayTicksChanged: replay.syncReplay()

    function casteCountsText() {
        var parts = []
        for (var i = 0; i < casteOrder.length; i++) {
            var n = stripCount(casteOrder[i][0])
            if (n !== "0")
                parts.push(casteOrder[i][1] + " " + n)
        }
        return parts.join(", ")
    }

    function fetchingCount() {
        var engaged = pills && pills.engaged ? pills.engaged.harvester : undefined
        return engaged === undefined ? "?" : String(engaged)
    }

    function threatPiece() {
        var n = threatCount()
        if (n < 0)
            return "threats not reported"
        if (n === 0)
            return "0 threats"
        return n + (n === 1 ? " threat" : " threats")
    }

    function lastEventText(event) {
        return event ? "last " + String(event.time || "").slice(0, 8) + " " + String(event.summary || "")
                     : "no events yet"
    }

    function summaryText() {
        return stripCount("units") + " units (" + casteCountsText() + ") · "
            + fetchingCount() + " fetching · " + threatPiece() + " · "
            + defenderWords() + " · " + stripCount("warrants") + " warrants · "
            + lastEventText(pills ? pills.lastEvent : null) + " · " + statusLine
    }

    OverseerHudTopBar {
        id: topBar
        hud: hudRoot
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.leftMargin: hudRoot.marginX
        anchors.rightMargin: hudRoot.marginX
        anchors.topMargin: hudRoot.marginY
    }

    // Small borderless text button that opens the unit drawer.
    Item {
        id: unitsButton
        objectName: "OverseerUnitsButton"
        x: hudRoot.marginX
        y: topBar.y + topBar.height
        width: unitsLab.implicitWidth + 16
        height: 28
        Accessible.role: Accessible.Button
        Accessible.name: hudRoot.drawerOpen ? "Hide units" : "Units"
        Accessible.description: "Open or close the unit list"
        Accessible.onPressAction: hudRoot.drawerOpen = !hudRoot.drawerOpen
        Text {
            id: unitsLab
            anchors.verticalCenter: parent.verticalCenter
            text: hudRoot.drawerOpen ? "Units ‹" : "Units ›"
            color: hudRoot.drawerOpen ? "#e8dcfb" : "#cdb2f7"
            font.pixelSize: 14
            font.weight: Font.Medium
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: hudRoot.drawerOpen = !hudRoot.drawerOpen
        }
    }

    OverseerHudSwarmPanel {
        id: swarmPanel
        hud: hudRoot
        x: hudRoot.marginX
        anchors.top: unitsButton.bottom
        anchors.topMargin: 6
        anchors.bottom: legend.top
        anchors.bottomMargin: 12
        width: Math.min(440, parent.width * 0.26)
    }

    Timer {
        id: retireArmTimer
        interval: 4000
        repeat: false
        onTriggered: hudRoot.retireArmed = false
    }

    OverseerHudInspector {
        id: inspectorPanel
        hud: hudRoot
        dispatchBarY: dispatchBar.y
        anchors.right: parent.right
        anchors.rightMargin: hudRoot.marginX
        anchors.top: topBar.bottom
        anchors.topMargin: 18
    }

    // Dispatch is the only way to give Arelis a job while chat is off (chat is
    // disabled while the Overseer is open). An overlay bar at bottom centre,
    // styled like the chat composer: one rounded plate, a borderless field,
    // Enter or the button sends.
    Rectangle {
        id: dispatchBar
        objectName: "OverseerDispatchBar"
        // Above the replay strip, centred, clear of the legend and Events.
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: replay.top
        anchors.bottomMargin: 20
        width: Math.max(320, Math.min(820, parent.width - 2 * hudRoot.marginX
                                       - 2 * (Math.max(legend.width, eventsButton.width) + 12)))
        height: 48
        radius: 24
        color: hudRoot.plateFill
        border.color: queryField.activeFocus ? "#a473f0" : hudRoot.plateEdge
        border.width: 1
        Accessible.role: Accessible.Grouping
        Accessible.name: "Dispatch"

        Row {
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left
            anchors.leftMargin: 10
            spacing: 8
            OverseerComboBox {
                id: modeBox
                objectName: "OverseerMissionMode"
                anchors.verticalCenter: parent.verticalCenter
                width: dispatchBar.width < 560 ? 140 : 176
                height: 32
                model: ["multi", "arxiv", "horizons", "wikipedia", "security_audit"]
                onActivated: hudRoot.missionMode = currentText
            }
            TextField {
                id: queryField
                objectName: "OverseerMissionQuery"
                Accessible.name: "Mission query"
                anchors.verticalCenter: parent.verticalCenter
                width: dispatchBar.width - modeBox.width - dispatchButton.width - 10 - 8 - 8 - 8
                height: 36
                placeholderText: width < 200 ? "Research query"
                                 : width < 300 ? "Give the sentinels a job"
                                             : "Give the sentinels a job: research query, planet, or topic"
                color: "#e8dcfb"
                placeholderTextColor: "#a090d4"
                font.pixelSize: 16
                background: Item {}
                onTextChanged: hudRoot.missionQuery = text
                onAccepted: dispatchButton.dispatch()
            }
            Rectangle {
                id: dispatchButton
                objectName: "OverseerDispatch"
                anchors.verticalCenter: parent.verticalCenter
                height: 34
                width: 100
                radius: 17
                color: "transparent"  // outline only: Emergency stop is the one filled control
                border.color: "#8b6cf2"
                function dispatch() {
                    hudRoot.hudCommand("dispatch", { mode: hudRoot.missionMode, query: hudRoot.missionQuery })
                }
                Accessible.role: Accessible.Button
                Accessible.name: "Dispatch"
                Accessible.description: "Send the mission in Mode with the query"
                Accessible.onPressAction: dispatchButton.dispatch()
                Text { anchors.centerIn: parent; text: "Dispatch"; color: "#e8dcfb"; font.pixelSize: 14 }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: dispatchButton.dispatch()
                }
            }
        }
    }

    Text {
        objectName: "OverseerCommandStatus"
        anchors.horizontalCenter: dispatchBar.horizontalCenter
        anchors.top: dispatchBar.bottom
        anchors.topMargin: 2
        text: hudRoot.commandStatus
        color: "#cdb2f7"
        font.pixelSize: 12
    }

    // The event list folds into an overlay opened from this text button.
    Item {
        id: eventsButton
        objectName: "OverseerEventsButton"
        x: parent.width - hudRoot.marginX - width
        anchors.verticalCenter: dispatchBar.verticalCenter
        width: eventsLab.implicitWidth + 16
        height: 28
        Accessible.role: Accessible.Button
        Accessible.name: hudRoot.eventsOpen ? "Hide events" : "Events"
        Accessible.description: "Open or close the event list"
        Accessible.onPressAction: hudRoot.eventsOpen = !hudRoot.eventsOpen
        Text {
            id: eventsLab
            anchors.verticalCenter: parent.verticalCenter
            text: hudRoot.eventsOpen ? "Events ˅" : "Events ˄"
            color: hudRoot.eventsOpen ? "#e8dcfb" : "#cdb2f7"
            font.pixelSize: 14
            font.weight: Font.Medium
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: hudRoot.eventsOpen = !hudRoot.eventsOpen
        }
    }

    OverseerHudConsole {
        id: consolePanel
        hud: hudRoot
        x: hudRoot.marginX
        width: parent.width - 2 * hudRoot.marginX
        anchors.bottom: dispatchBar.top
        anchors.bottomMargin: 12
    }

    // Legend (GAP item 11): bottom left, above the replay strip. One row per
    // caste: dot, name, live count, role.
    readonly property var legendRows: [
        ["warden", "Warden", "#a473f0", "guards the core"],
        ["harvester", "Harvester", "#8fd3ff", "fetches sources"],
        ["sanitizer", "Sanitizer", "#f2c56b", "checks results"],
        ["tripwire", "Tripwire", "#7ee0c8", "watches the edge"],
        ["stalker", "Stalker", "#e879f9", "hunts threats"]
    ]

    Rectangle {
        id: legend
        objectName: "OverseerLegend"
        x: hudRoot.marginX
        anchors.bottom: replay.top
        anchors.bottomMargin: 12
        width: legendColumn.implicitWidth + 24
        height: legendColumn.implicitHeight + 20
        radius: 8
        color: hudRoot.plateFill
        border.color: hudRoot.plateEdge
        border.width: 1
        Accessible.role: Accessible.Grouping
        Accessible.name: "Legend"

        Column {
            id: legendColumn
            x: 12
            y: 10
            spacing: 4
            Repeater {
                model: hudRoot.legendRows
                Row {
                    required property var modelData
                    objectName: "OverseerLegend_" + modelData[0]
                    spacing: 8
                    Accessible.role: Accessible.StaticText
                    Accessible.name: modelData[1] + " " + hudRoot.stripCount(modelData[0]) + ", " + modelData[3]
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        anchors.verticalCenter: parent.verticalCenter
                        color: parent.modelData[2]
                    }
                    Text {
                        width: 70
                        text: parent.modelData[1]
                        color: "#e8dcfb"
                        font.family: hudRoot.titleFamily
                        font.pixelSize: 13
                        font.weight: Font.Medium
                    }
                    Text {
                        width: 28
                        text: hudRoot.stripCount(parent.modelData[0])
                        color: "#e8dcfb"
                        font.family: hudRoot.monoFamily
                        font.pixelSize: 13
                    }
                    Text {
                        text: parent.modelData[3]
                        color: "#cdb2f7"
                        font.family: hudRoot.titleFamily
                        font.pixelSize: 13
                    }
                }
            }
            Text {
                objectName: "OverseerLegendFooter"
                topPadding: 2
                text: "Red eyes appear only on a real threat."
                color: "#cdb2f7"
                font.family: hudRoot.titleFamily
                font.pixelSize: 12
            }
        }
    }

    OverseerHudReplay {
        id: replay
        hud: hudRoot
        x: hudRoot.marginX
        width: parent.width - 2 * hudRoot.marginX
        anchors.bottom: parent.bottom
        anchors.bottomMargin: hudRoot.marginY
    }
}
