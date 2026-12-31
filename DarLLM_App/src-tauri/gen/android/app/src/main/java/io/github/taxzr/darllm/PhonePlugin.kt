package io.github.taxzr.darllm

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.provider.Settings
import android.view.View
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.view.WindowCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.Permission
import app.tauri.annotation.PermissionCallback
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.io.File

@InvokeArg
class BarsArgs {
  var dark: Boolean = false
  lateinit var sheet: String
}

@InvokeArg
class IconArgs {
  lateinit var colour: String
}

@InvokeArg
class InstallArgs {
  lateinit var path: String
}

@InvokeArg
class WorkArgs {
  lateinit var kind: String
  var on: Boolean = false
}

/** Android has it since version 17. Before that every app may reach the home network. */
private const val HOME_NETWORK = "android.permission.ACCESS_LOCAL_NETWORK"

/** What only Android can do for src-tauri/src/mobile.rs. The page cannot reach it. */
@TauriPlugin(permissions = [Permission(strings = [HOME_NETWORK], alias = "homeNetwork")])
class PhonePlugin(private val activity: Activity) : Plugin(activity) {
  /** Android runs programs of an app only from this folder. */
  @Command
  fun engineFolder(invoke: Invoke) {
    invoke.resolve(JSObject().put("path", activity.applicationInfo.nativeLibraryDir))
  }

  /** What the chip and its graphics are called. The page asks only after the user agreed. */
  @Command
  fun chip(invoke: Invoke) {
    val names = JSObject().put("gpu", Graphics.name())
    if (Build.VERSION.SDK_INT >= 31) names.put("maker", Build.SOC_MANUFACTURER).put("model", Build.SOC_MODEL)
    invoke.resolve(names)
  }

  /** What the user calls this phone, for the list on their computer. */
  @Command
  fun deviceName(invoke: Invoke) {
    val given = Settings.Global.getString(activity.contentResolver, Settings.Global.DEVICE_NAME)
    invoke.resolve(JSObject().put("name", given?.takeIf { it.isNotBlank() } ?: "${Build.MANUFACTURER} ${Build.MODEL}"))
  }

  /** Whether the user's computer can be reached. Asks the user when Android wants that. */
  @Command
  fun homeNetwork(invoke: Invoke) {
    if (mayReachHome()) return invoke.resolve(JSObject().put("allowed", true))
    requestPermissionForAlias("homeNetwork", invoke, "homeNetworkAnswered")
  }

  @PermissionCallback
  fun homeNetworkAnswered(invoke: Invoke) = invoke.resolve(JSObject().put("allowed", mayReachHome()))

  private fun mayReachHome() = Build.VERSION.SDK_INT < 37 ||
    ContextCompat.checkSelfPermission(activity, HOME_NETWORK) == PackageManager.PERMISSION_GRANTED

  /** Colours what is around the page like --sheet in styles.css. */
  @Command
  fun bars(invoke: Invoke) {
    val args = invoke.parseArgs(BarsArgs::class.java)
    val sheet = Color.parseColor(args.sheet)
    activity.runOnUiThread {
      activity.findViewById<View>(android.R.id.content).setBackgroundColor(sheet)
      WindowCompat.getInsetsController(activity.window, activity.window.decorView).apply {
        isAppearanceLightStatusBars = !args.dark
        isAppearanceLightNavigationBars = !args.dark
      }
      invoke.resolve()
    }
  }

  @Command
  fun icon(invoke: Invoke) = invoke.resolve(JSObject().put("colour", AppIcon.current(activity)))

  @Command
  fun restartWithIcon(invoke: Invoke) {
    val colour = invoke.parseArgs(IconArgs::class.java).colour
    if (!AppIcon.exists(colour)) return invoke.reject("$colour is not a colour of the icon.")
    activity.runOnUiThread {
      AppIcon.restartWith(activity, colour)
      invoke.resolve()
    }
  }

  /**
   * Opens Android's own screen for installing the file, which asks the user. The first time it
   * sends them to the setting that lets DarLLM bring apps, and goes on after it.
   */
  @Command
  fun install(invoke: Invoke) {
    val file = File(invoke.parseArgs(InstallArgs::class.java).path)
    try {
      val address = FileProvider.getUriForFile(activity, "${activity.packageName}.fileprovider", file)
      val open = Intent(Intent.ACTION_VIEW)
        .setDataAndType(address, "application/vnd.android.package-archive")
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
      activity.startActivity(open)
      invoke.resolve()
    } catch (error: RuntimeException) {
      invoke.reject(error.toString())
    }
  }

  /** Work started or ended. While there is any, Android keeps the app running. */
  @Command
  fun work(invoke: Invoke) {
    val args = invoke.parseArgs(WorkArgs::class.java)
    activity.runOnUiThread {
      if (args.on && args.kind == WorkService.DOWNLOAD && Build.VERSION.SDK_INT >= 33) {
        // Android asks once. The download goes on whatever the answer is.
        ActivityCompat.requestPermissions(activity, arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
      }
      WorkService.change(activity.applicationContext, args.kind, args.on)
      invoke.resolve()
    }
  }
}
