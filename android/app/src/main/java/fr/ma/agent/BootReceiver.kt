package fr.ma.agent

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings

/** Au démarrage du téléphone, la voix du poste revient : si l'overlay est autorisé, le service
 *  se relance tout seul pour que l'agent puisse parler à tout moment, même après un reboot. */
class BootReceiver : BroadcastReceiver() {
  override fun onReceive(c: Context, intent: Intent?) {
    val boot = intent?.action == Intent.ACTION_BOOT_COMPLETED ||
      intent?.action == "android.intent.action.LOCKED_BOOT_COMPLETED"
    if (!boot || !Settings.canDrawOverlays(c)) return
    val i = Intent(c, JarvisService::class.java)
    if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i) else c.startService(i)
  }
}
