package io.github.taxzr.darllm

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

/** Keeps the app running while a model downloads or answers, and says so in a notification. */
class WorkService : Service() {
  private var lock: PowerManager.WakeLock? = null

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onCreate() {
    super.onCreate()
    val channel = NotificationChannel(CHANNEL, getString(R.string.work_channel), NotificationManager.IMPORTANCE_LOW)
    getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    lock = getSystemService(PowerManager::class.java)
      .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DarLLM:work")
      .apply { acquire(MOST_HOURS * 60 * 60 * 1000L) }
  }

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    var types = 0
    if (DOWNLOAD in now) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
    if (ANSWER in now || now.isEmpty()) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
    val open = PendingIntent.getActivity(this, 0, Intent(this, DarActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
    val notification = NotificationCompat.Builder(this, CHANNEL)
      .setSmallIcon(R.drawable.ic_work)
      .setColor(AppIcon.notificationColour(this))
      .setContentTitle(getString(if (DOWNLOAD in now) R.string.work_download else R.string.work_answer))
      .setContentIntent(open)
      .setOngoing(true)
      .setSilent(true)
      .build()
    try {
      // Android wants to hear this after every start, also when the work ended meanwhile.
      ServiceCompat.startForeground(this, 1, notification, types)
    } catch (error: RuntimeException) {
      Log.w("DarLLM", "Android does not let the work go on in the background", error)
    }
    if (now.isEmpty()) stopSelf()
    return START_NOT_STICKY
  }

  /** Android allows six hours of downloads a day. What arrived is kept. */
  override fun onTimeout(startId: Int, fgsType: Int) = stopSelf()

  override fun onDestroy() {
    lock?.takeIf { it.isHeld }?.release()
    super.onDestroy()
  }

  companion object {
    const val DOWNLOAD = "download"
    const val ANSWER = "answer"
    private const val CHANNEL = "work"
    private const val MOST_HOURS = 6

    /** What goes on now. Used on the main thread only. */
    private val now = mutableSetOf<String>()

    fun change(context: Context, kind: String, on: Boolean) {
      if (!(if (on) now.add(kind) else now.remove(kind))) return
      val intent = Intent(context, WorkService::class.java)
      try {
        ContextCompat.startForegroundService(context, intent)
      } catch (error: RuntimeException) {
        // Not allowed from the background. The work goes on for as long as the app stays.
        Log.w("DarLLM", "The work has no service", error)
        if (now.isEmpty()) context.stopService(intent)
      }
    }
  }
}
