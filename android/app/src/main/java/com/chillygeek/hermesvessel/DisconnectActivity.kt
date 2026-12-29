package com.chillygeek.hermesvessel

import android.app.Activity
import android.os.Bundle
import android.widget.Toast

/** The "Disconnect" shortcut on the app icon: ends the call without opening the app. */
class DisconnectActivity : Activity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    val inCall = TalkState.running.value
    if (inCall) TalkService.stop(this)
    Toast.makeText(this, if (inCall) "Disconnected" else "No call to disconnect", Toast.LENGTH_SHORT).show()
    finish()
  }
}
