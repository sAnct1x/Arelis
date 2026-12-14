import QtQuick

// The Sentinels close button, drawn inside the Overseer scene aligned with the top header.
Item {
    id: mote
    objectName: "SentinelCloseMote"
    signal activated()
    // 0 at the design mote (lower right), 1 at the top-right corner.
    property real flight: 1
    readonly property real homeX: Math.max(8, (parent ? parent.width : 0) - 42)
    x: 1210 + (homeX - 1210) * flight
    y: 1046 + (16 - 1046) * flight
    width: 28
    height: 28
    z: 6
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: "Close"
    Accessible.description: "Close (Esc)"
    Accessible.focusable: true
    Accessible.onPressAction: mote.activated()
    Keys.onReturnPressed: mote.activated()
    Keys.onEnterPressed: mote.activated()
    Keys.onSpacePressed: mote.activated()

    Rectangle {
        anchors.fill: parent
        radius: 14
        color: hover.hovered ? "#e62d2148" : "#cc161124"
        border.width: mote.activeFocus ? 2 : 1
        border.color: mote.activeFocus ? "#ffffff" : (hover.hovered ? "#b89bff" : "#55a78bfa")
        Text {
            anchors.centerIn: parent
            text: "\u00d7"
            color: "#efe8ff"
            font.pixelSize: 16
        }
    }
    TapHandler { onTapped: mote.activated() }
    HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
}
