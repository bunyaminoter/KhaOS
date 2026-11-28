package com.khaos.khaos_pulse

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.speech.RecognizerIntent
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {

    companion object {
        private const val CHANNEL_NAME = "com.khaos.pulse/bridge"
        private const val REQ_SPEECH = 2001
        private const val REQ_NOTIF = 2002
    }

    private var bridgeChannel: MethodChannel? = null
    private var pendingSpeechResult: MethodChannel.Result? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL_NAME)
        bridgeChannel = channel

        PulseMediaService.onCommand = { action, params ->
            runOnUiThread {
                bridgeChannel?.invokeMethod(
                    "onWatchCommand",
                    mapOf("action" to action, "params" to params)
                )
            }
        }

        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "startMediaBridge" -> {
                    ensureNotificationPermission()
                    val intent = Intent(this, PulseMediaService::class.java)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        startForegroundService(intent)
                    } else {
                        startService(intent)
                    }
                    result.success(true)
                }

                "stopMediaBridge" -> {
                    stopService(Intent(this, PulseMediaService::class.java))
                    result.success(true)
                }

                "updateMediaMetadata" -> {
                    val title = call.argument<String>("title") ?: "KhaOS PC Medya"
                    val artist = call.argument<String>("artist") ?: "PC Bağlı"
                    val isPlaying = call.argument<Boolean>("isPlaying") ?: true
                    val volume = call.argument<Int>("volume") ?: 50
                    PulseMediaService.updateMetadata(title, artist, isPlaying, volume)
                    result.success(true)
                }

                "isMediaBridgeRunning" -> {
                    result.success(PulseMediaService.isRunning)
                }

                "requestNotificationPermission" -> {
                    ensureNotificationPermission()
                    result.success(true)
                }

                "startVoiceRecognition" -> {
                    if (pendingSpeechResult != null) {
                        result.error("BUSY", "Ses tanıma zaten açık.", null)
                        return@setMethodCallHandler
                    }
                    val speechIntent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                        putExtra(
                            RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                            RecognizerIntent.LANGUAGE_MODEL_FREE_FORM
                        )
                        putExtra(RecognizerIntent.EXTRA_LANGUAGE, "tr-TR")
                        putExtra(RecognizerIntent.EXTRA_PROMPT, "KhaOS'a komut söyleyin")
                    }
                    if (speechIntent.resolveActivity(packageManager) == null) {
                        result.error(
                            "NO_SPEECH_RECOGNIZER",
                            "Cihazda konuşma tanıma servisi bulunamadı.",
                            null
                        )
                        return@setMethodCallHandler
                    }
                    pendingSpeechResult = result
                    @Suppress("DEPRECATION")
                    startActivityForResult(speechIntent, REQ_SPEECH)
                }

                else -> result.notImplemented()
            }
        }
    }

    private fun ensureNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
                PackageManager.PERMISSION_GRANTED
            ) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIF)
            }
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_SPEECH) {
            val res = pendingSpeechResult
            pendingSpeechResult = null
            if (res == null) return
            if (resultCode == Activity.RESULT_OK && data != null) {
                val matches = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
                res.success(matches?.firstOrNull())
            } else {
                res.success(null)
            }
        }
    }

    override fun onDestroy() {
        PulseMediaService.onCommand = null
        super.onDestroy()
    }
}
