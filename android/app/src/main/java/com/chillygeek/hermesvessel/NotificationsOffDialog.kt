package com.chillygeek.hermesvessel

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable

/** Shown before a call whose notification (and hang-up button) Android would hide. */
@Composable
fun NotificationsOffDialog(onSettings: () -> Unit, onCallAnyway: () -> Unit, onDismiss: () -> Unit) {
  AlertDialog(
    onDismissRequest = onDismiss,
    title = { Text("Call notifications are off") },
    text = {
      Text("There will be no hang-up button in your notifications. You can still end the call in the app.")
    },
    confirmButton = { TextButton(onClick = onSettings) { Text("Open settings") } },
    dismissButton = { TextButton(onClick = onCallAnyway) { Text("Call anyway") } },
  )
}
