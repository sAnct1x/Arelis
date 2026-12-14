package app.arelis

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun MemoryScreen(
    items: List<FactRow>,
    draft: String,
    error: String,
    busy: Boolean,
    onPhone: Boolean,
    onBack: () -> Unit,
    onDraftChange: (String) -> Unit,
    onAdd: () -> Unit,
    onForget: (FactRow) -> Unit,
) {
    EmberScreen {
        ScreenTop(title = "memory", onBack = onBack, backLabel = "← talk")
        Spacer(Modifier.height(12.dp))
        Text(
            if (onPhone) {
                "Showing facts mirrored from the house. Gemma sees these offline. Editing waits until the PC is back."
            } else {
                "Durable facts mirrored to your phone so offline answers stay personal."
            },
            color = Campfire.dim,
            fontSize = 13.sp,
            lineHeight = 18.sp,
        )
        if (error.isNotBlank()) {
            Spacer(Modifier.height(8.dp))
            Text(error, color = Campfire.danger, fontSize = 13.sp)
        }
        Spacer(Modifier.height(12.dp))
        if (items.isEmpty() && error.isBlank() && !busy) {
            Box(
                Modifier.weight(1f).fillMaxWidth(),
                contentAlignment = Alignment.Center,
            ) {
                EmptyHint(
                    "no active facts",
                    if (onPhone) "Connect to the PC once to sync your facts." else "Add a fact below or teach her in chat.",
                )
            }
        } else {
            LazyColumn(
                modifier = Modifier.weight(1f).fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(items, key = { "${it.id}:${it.text.hashCode()}" }) { row ->
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(EmberShape)
                            .background(Campfire.bg1)
                            .border(1.dp, Campfire.rim, EmberShape)
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(row.text, color = Campfire.text, fontSize = 15.sp, lineHeight = 20.sp)
                            val meta = listOf(row.source, row.createdAt.take(10)).filter { it.isNotBlank() }.joinToString(" · ")
                            if (meta.isNotBlank()) {
                                Spacer(Modifier.height(4.dp))
                                Text(meta, color = Campfire.hint, fontSize = 11.sp)
                            }
                        }
                        if (!onPhone && row.id > 0) {
                            GhostLink("forget", { onForget(row) })
                        }
                    }
                }
            }
        }
        if (!onPhone) {
            Spacer(Modifier.height(10.dp))
            Row(
                Modifier
                    .fillMaxWidth()
                    .imePadding()
                    .clip(EmberDock)
                    .background(Campfire.well)
                    .border(1.dp, Campfire.rim, EmberDock)
                    .padding(horizontal = 14.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                BasicTextField(
                    value = draft,
                    onValueChange = onDraftChange,
                    textStyle = TextStyle(color = Campfire.text, fontSize = 15.sp),
                    cursorBrush = SolidColor(Campfire.accent),
                    modifier = Modifier.weight(1f).padding(vertical = 8.dp),
                    decorationBox = { inner ->
                        if (draft.isEmpty()) {
                            Text("add a fact for arelis", color = Campfire.coal, fontSize = 15.sp)
                        }
                        inner()
                    },
                )
                GhostLink(if (busy) "…" else "save", { if (!busy && draft.isNotBlank()) onAdd() })
            }
        }
    }
}
