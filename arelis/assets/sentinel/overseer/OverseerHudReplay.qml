import QtQuick

Item {
    id: replay
    objectName: "OverseerReplay"
    required property var hud
    height: 48

    // Replay strip (GAP item 12): the last 10 minutes, one tick per event,
    // coloured by type, the playhead at now on the right. Ticks are plain
    // Rectangles placed once at their own time inside a track that slides
    // left on a 4 Hz clock, so the scene graph batches them into one draw and
    // nothing is rebuilt per poll. Clicking a tick opens the event list at
    // that event. There is no scrubbing.
    readonly property real replayWindow: 600
    readonly property var replayColors: ({
        "fetch": "#8fd3ff",
        "result": "#cdb2f7",
        "tripwire": "#7ee0c8",
        "threat": "#ff6b9a",
        "other": "#6f5a9e"
    })
    property real replayNow: Date.now() / 1000
    property int replayLastSeq: -1

    ListModel { id: replayModel }

    function syncReplay() {
        var rows = hud.replayTicks || []
        var newest = rows.length ? rows[rows.length - 1].seq : -1
        // A new hive (seq restarted) or a reset log: start over.
        if (newest < replayLastSeq) {
            replayModel.clear()
            replayLastSeq = -1
        }
        for (var i = 0; i < rows.length; i++) {
            var r = rows[i]
            if (r.seq > replayLastSeq) {
                replayModel.append({ seq: r.seq, t: r.t, kind: String(r.kind || "other") })
                replayLastSeq = r.seq
            }
        }
        pruneReplay()
    }

    function pruneReplay() {
        var start = replayNow - replayWindow
        var n = 0
        while (n < replayModel.count && replayModel.get(n).t < start)
            n++
        if (n > 0)
            replayModel.remove(0, n)
    }

    function nearestReplayTick(px) {
        var best = -1
        var bestDist = 8
        for (var i = 0; i < replayModel.count; i++) {
            var d = Math.abs(replayTrack.x + replayTrack.xFor(replayModel.get(i).t) - px)
            if (d <= bestDist) {
                bestDist = d
                best = replayModel.get(i).seq
            }
        }
        return best
    }

    Component.onCompleted: syncReplay()

    Timer {
        interval: 250
        running: replay.hud.visible
        repeat: true
        onTriggered: {
            replay.replayNow = Date.now() / 1000
            replay.pruneReplay()
        }
    }

    Accessible.role: Accessible.Button
    Accessible.name: "Replay, last 10 minutes, " + replayModel.count + " events"
    Accessible.description: "Open the event list at the newest event"
    Accessible.onPressAction: replay.hud.openReplayTick(replayModel.count ? replayModel.get(replayModel.count - 1).seq : -1)

    Row {
        id: replayKey
        spacing: 14
        height: 14
        Text {
            text: "Replay · last 10 min"
            color: "#cdb2f7"
            font.family: replay.hud.titleFamily
            font.pixelSize: 12
        }
        Repeater {
            model: [["fetch", "fetch"], ["result", "result in"], ["tripwire", "tripwire check"], ["threat", "threat"]]
            Row {
                required property var modelData
                spacing: 4
                Rectangle { width: 2; height: 10; anchors.verticalCenter: parent.verticalCenter; color: replay.replayColors[parent.modelData[0]] }
                Text { text: parent.modelData[1]; color: "#cdb2f7"; font.family: replay.hud.titleFamily; font.pixelSize: 11 }
            }
        }
    }

    Item {
        id: replayBand
        y: 18
        width: parent.width
        height: 16
        clip: true
        Rectangle { y: parent.height - 1; width: parent.width; height: 1; color: replay.hud.plateEdge }
        Item {
            id: replayTrack
            objectName: "OverseerReplayTrack"
            readonly property real pxPerSec: replayBand.width / replay.replayWindow
            // Ticks keep their x for life; only this offset moves.
            readonly property real origin: Math.floor(replay.replayNow / 3600) * 3600 - 3600
            function xFor(t) { return (t - origin) * pxPerSec }
            x: -(replay.replayNow - replay.replayWindow - origin) * pxPerSec
            height: parent.height
            Repeater {
                model: replayModel
                Rectangle {
                    required property real t
                    required property string kind
                    x: replayTrack.xFor(t)
                    y: kind === "threat" ? 0 : 5
                    width: 2
                    height: parent.height - y
                    color: replay.replayColors[kind] || replay.replayColors.other
                }
            }
        }
        Rectangle {
            objectName: "OverseerReplayPlayhead"
            x: parent.width - 2
            width: 2
            height: parent.height
            color: "#e8dcfb"
        }
    }

    MouseArea {
        x: replayBand.x
        y: replayBand.y - 4
        width: replayBand.width
        height: replayBand.height + 8
        cursorShape: Qt.PointingHandCursor
        onClicked: (mouse) => {
            var seq = replay.nearestReplayTick(mouse.x)
            if (seq >= 0)
                replay.hud.openReplayTick(seq)
        }
    }

    Text {
        y: 36
        text: "-10 min"
        color: "#cdb2f7"
        font.family: replay.hud.monoFamily
        font.pixelSize: 11
    }
    Text {
        y: 36
        x: (parent.width - width) / 2
        text: "-5"
        color: "#cdb2f7"
        font.family: replay.hud.monoFamily
        font.pixelSize: 11
    }
    Text {
        y: 36
        x: parent.width - width
        text: "now"
        color: "#cdb2f7"
        font.family: replay.hud.monoFamily
        font.pixelSize: 11
    }
}
