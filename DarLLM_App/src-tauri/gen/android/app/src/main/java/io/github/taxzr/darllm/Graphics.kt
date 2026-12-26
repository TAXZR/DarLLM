package io.github.taxzr.darllm

import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.GLES20

/** The graphics of the phone. Android tells their name only to a program that draws. */
object Graphics {
  /** Prepares to draw on a surface of one pixel that nobody sees. Empty when that fails. */
  fun name(): String {
    val display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
    if (!EGL14.eglInitialize(display, null, 0, null, 0)) return ""
    val wanted = intArrayOf(
      EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT, EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT, EGL14.EGL_NONE
    )
    val configs = arrayOfNulls<EGLConfig>(1)
    if (!EGL14.eglChooseConfig(display, wanted, 0, configs, 0, 1, IntArray(1), 0)) return ""
    val config = configs[0] ?: return ""
    val version = intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE)
    val context = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT, version, 0)
    val surface = EGL14.eglCreatePbufferSurface(display, config, intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0)
    try {
      if (!EGL14.eglMakeCurrent(display, surface, surface, context)) return ""
      return GLES20.glGetString(GLES20.GL_RENDERER).orEmpty()
    } finally {
      // Not eglTerminate: the page draws with the same display.
      EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
      if (surface != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, surface)
      if (context != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(display, context)
    }
  }
}
