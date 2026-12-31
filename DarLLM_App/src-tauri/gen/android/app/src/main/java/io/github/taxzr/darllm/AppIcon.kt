package io.github.taxzr.darllm

import android.app.Activity
import android.app.ActivityManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
import android.content.pm.PackageManager.DONT_KILL_APP
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Process

/** The colour of the icon. The manifest has one <activity-alias> for each, and only one is on. */
object AppIcon {
  private const val FIRST = "night"
  private val names = mapOf(FIRST to "MainActivity") +
    listOf("charcoal", "palm", "lavender", "snow", "cloud").associateWith { "icon_$it" }

  /** What stands behind the white logo in a notification. */
  private val behind = mapOf(
    FIRST to R.color.ic_work_night,
    "charcoal" to R.color.ic_work_charcoal,
    "palm" to R.color.ic_work_palm,
    "lavender" to R.color.ic_work_lavender,
    "snow" to R.color.ic_work_snow,
    "cloud" to R.color.ic_work_cloud,
  )

  private fun component(context: Context, colour: String) = ComponentName(context.packageName, "io.github.taxzr.darllm.${names.getValue(colour)}")

  fun exists(colour: String) = colour in names

  fun current(context: Context): String =
    names.keys.find { context.packageManager.getComponentEnabledSetting(component(context, it)) == COMPONENT_ENABLED_STATE_ENABLED } ?: FIRST

  fun notificationColour(context: Context) = context.getColor(behind.getValue(current(context)))

  /** The rest happens in RestartActivity, which outlives this process. */
  fun restartWith(activity: Activity, colour: String) {
    val restart = Intent(activity, RestartActivity::class.java)
      .putExtra(RestartActivity.PROCESS, Process.myPid())
      .putExtra(RestartActivity.COLOUR, colour)
      .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
    activity.startActivity(restart)
  }

  fun change(context: Context, colour: String) {
    val packages = context.packageManager
    // The new one first: without any, the app would be gone from the home screen.
    packages.setComponentEnabledSetting(component(context, colour), COMPONENT_ENABLED_STATE_ENABLED, DONT_KILL_APP)
    for (other in names.keys - colour) {
      packages.setComponentEnabledSetting(component(context, other), COMPONENT_ENABLED_STATE_DISABLED, DONT_KILL_APP)
    }
  }

  fun open(context: Context, colour: String) = context.startActivity(Intent.makeRestartActivityTask(component(context, colour)))
}

/**
 * Closes the app, changes its icon and opens it again. It has a process of its own: Android gives
 * an activity to the old process of the app for as long as it sees one, and that one is ending.
 */
class RestartActivity : Activity() {
  private val main = Handler(Looper.getMainLooper())

  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    val old = intent.getIntExtra(PROCESS, 0)
    val colour = intent.getStringExtra(COLOUR)
    if (colour == null || !AppIcon.exists(colour)) return finish()
    if (old != 0) Process.killProcess(old)
    openAfter(old, colour, MOST_WAITS)
  }

  private fun openAfter(old: Int, colour: String, waits: Int) {
    val running = getSystemService(ActivityManager::class.java).runningAppProcesses.orEmpty()
    if (waits > 0 && running.any { it.pid == old }) {
      main.postDelayed({ openAfter(old, colour, waits - 1) }, WAIT)
      return
    }
    AppIcon.change(this, colour)
    AppIcon.open(this, colour)
    finish()
  }

  override fun onDestroy() {
    super.onDestroy()
    Process.killProcess(Process.myPid())
  }

  companion object {
    const val PROCESS = "process"
    const val COLOUR = "colour"
    private const val WAIT = 50L
    private const val MOST_WAITS = 100
  }
}
