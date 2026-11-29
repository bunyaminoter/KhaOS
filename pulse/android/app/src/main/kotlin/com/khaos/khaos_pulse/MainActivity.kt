package com.khaos.khaos_pulse

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.provider.ContactsContract
import android.speech.RecognizerIntent
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import kotlin.math.sqrt

class MainActivity : FlutterActivity() {

    companion object {
        private const val CHANNEL_NAME = "com.khaos.pulse/bridge"
        private const val REQ_SPEECH = 2001
        private const val REQ_NOTIF = 2002
        private const val REQ_CONTACTS = 2003
        private const val REQ_WATCH_VOICE = 2004
    }

    private var bridgeChannel: MethodChannel? = null
    private var pendingSpeechResult: MethodChannel.Result? = null
    private var pendingContactsResult: MethodChannel.Result? = null
    private var pendingWatchVoiceResult: MethodChannel.Result? = null

    @Volatile
    private var isRecordingWatchAudio: Boolean = false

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

                "readPhoneContacts" -> {
                    if (pendingContactsResult != null) {
                        result.error("BUSY", "Rehber okuma işlemi zaten sürüyor.", null)
                        return@setMethodCallHandler
                    }
                    if (checkSelfPermission(Manifest.permission.READ_CONTACTS) ==
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        loadAndReturnContacts(result)
                    } else {
                        pendingContactsResult = result
                        requestPermissions(arrayOf(Manifest.permission.READ_CONTACTS), REQ_CONTACTS)
                    }
                }

                "getBluetoothWatchInfo" -> {
                    val audioMgr = getSystemService(AUDIO_SERVICE) as AudioManager
                    val dev = findBluetoothScoDevice(audioMgr)
                    val needsPermission = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                        checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) !=
                        PackageManager.PERMISSION_GRANTED
                    result.success(
                        mapOf(
                            "connected" to (dev != null),
                            "name" to (dev?.productName?.toString() ?: ""),
                            "needsPermission" to needsPermission
                        )
                    )
                }

                "recordWatchAudio" -> {
                    if (pendingWatchVoiceResult != null || isRecordingWatchAudio) {
                        result.error("BUSY", "Saat mikrofonu kaydı zaten sürüyor.", null)
                        return@setMethodCallHandler
                    }
                    val missing = mutableListOf<String>()
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) !=
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        missing.add(Manifest.permission.RECORD_AUDIO)
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                        checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) !=
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        missing.add(Manifest.permission.BLUETOOTH_CONNECT)
                    }
                    if (missing.isEmpty()) {
                        startWatchAudioCapture(result)
                    } else {
                        pendingWatchVoiceResult = result
                        requestPermissions(missing.toTypedArray(), REQ_WATCH_VOICE)
                    }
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

    private fun loadAndReturnContacts(res: MethodChannel.Result) {
        Thread {
            try {
                val contacts = LinkedHashMap<String, String>()
                val projection = arrayOf(
                    ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                    ContactsContract.CommonDataKinds.Phone.NUMBER
                )
                contentResolver.query(
                    ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                    projection,
                    null,
                    null,
                    "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} ASC"
                )?.use { cursor ->
                    val nameIdx = cursor.getColumnIndexOrThrow(
                        ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME
                    )
                    val numIdx = cursor.getColumnIndexOrThrow(
                        ContactsContract.CommonDataKinds.Phone.NUMBER
                    )
                    while (cursor.moveToNext()) {
                        val name = cursor.getString(nameIdx)?.trim() ?: continue
                        val phone = cursor.getString(numIdx)?.trim() ?: continue
                        val digitCount = phone.count { it.isDigit() }
                        if (name.isNotEmpty() && digitCount >= 7 && !contacts.containsKey(name)) {
                            contacts[name] = phone
                        }
                    }
                }
                runOnUiThread { res.success(contacts) }
            } catch (e: Exception) {
                runOnUiThread { res.error("CONTACTS_ERROR", e.message, null) }
            }
        }.start()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_CONTACTS) {
            val res = pendingContactsResult
            pendingContactsResult = null
            if (res == null) return
            val granted = grantResults.isNotEmpty() &&
                grantResults[0] == PackageManager.PERMISSION_GRANTED
            if (granted) {
                loadAndReturnContacts(res)
            } else {
                res.error("PERMISSION_DENIED", "Telefon rehberi izni verilmedi.", null)
            }
        } else if (requestCode == REQ_WATCH_VOICE) {
            val res = pendingWatchVoiceResult
            pendingWatchVoiceResult = null
            if (res == null) return
            val hasMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            if (hasMic) {
                startWatchAudioCapture(res)
            } else {
                res.error("PERMISSION_DENIED", "Mikrofon ve Bluetooth izni gerekli.", null)
            }
        }
    }

    private fun findBluetoothScoDevice(audioMgr: AudioManager): AudioDeviceInfo? {
        val comm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            audioMgr.availableCommunicationDevices
                .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        } else {
            emptyList()
        }
        val candidates = if (comm.isNotEmpty()) {
            comm
        } else {
            audioMgr.getDevices(AudioManager.GET_DEVICES_ALL)
                .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        }
        return candidates.firstOrNull {
            val n = it.productName?.toString()?.lowercase() ?: ""
            n.contains("watch") || n.contains("huawei")
        } ?: candidates.firstOrNull()
    }

    private fun findBluetoothScoInput(audioMgr: AudioManager): AudioDeviceInfo? {
        val inputs = audioMgr.getDevices(AudioManager.GET_DEVICES_INPUTS)
            .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        return inputs.firstOrNull {
            val n = it.productName?.toString()?.lowercase() ?: ""
            n.contains("watch") || n.contains("huawei")
        } ?: inputs.firstOrNull()
    }

    private fun startWatchAudioCapture(res: MethodChannel.Result) {
        Thread {
            isRecordingWatchAudio = true
            val audioMgr = getSystemService(AUDIO_SERVICE) as AudioManager
            val prevMode = audioMgr.mode
            var recorder: AudioRecord? = null
            var scoCommSet = false
            var scoLegacyStarted = false

            try {
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                    PackageManager.PERMISSION_GRANTED
                ) {
                    WatchMicService.start(this)
                }
                PulseMediaService.pauseKeepAliveAudio()

                val targetDev = findBluetoothScoDevice(audioMgr)
                val scoInputHint = findBluetoothScoInput(audioMgr)
                val hasRealSco = (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                    audioMgr.availableCommunicationDevices.any {
                        it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                    }) || (scoInputHint != null)

                val devName = targetDev?.productName?.toString() ?: ""
                var usedWatchMic = false

                if (hasRealSco) {
                    PulseMediaService.updateStatusBanner("⌚ Dinliyor...", "Saate konuşun")
                    audioMgr.mode = AudioManager.MODE_IN_COMMUNICATION
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                        if (targetDev != null && audioMgr.setCommunicationDevice(targetDev)) {
                            scoCommSet = true
                            val deadline = System.currentTimeMillis() + 2200L
                            while (System.currentTimeMillis() < deadline) {
                                val active = audioMgr.communicationDevice
                                if (active?.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
                                    usedWatchMic = true
                                    break
                                }
                                Thread.sleep(100)
                            }
                        }
                    } else if (targetDev != null) {
                        @Suppress("DEPRECATION")
                        audioMgr.startBluetoothSco()
                        @Suppress("DEPRECATION")
                        audioMgr.isBluetoothScoOn = true
                        scoLegacyStarted = true
                        usedWatchMic = true
                        Thread.sleep(800)
                    }
                } else {
                    PulseMediaService.updateStatusBanner("🎤 Dinliyor...", "Konuşun")
                    audioMgr.mode = AudioManager.MODE_NORMAL
                }

                var sampleRate = 16000
                var minBuf = AudioRecord.getMinBufferSize(
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT
                )
                if (minBuf <= 0) {
                    sampleRate = 8000
                    minBuf = AudioRecord.getMinBufferSize(
                        sampleRate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT
                    )
                }
                val bufSize = maxOf(minBuf * 2, (sampleRate * 2) / 5)
                val primarySource = if (usedWatchMic) {
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION
                } else {
                    MediaRecorder.AudioSource.VOICE_RECOGNITION
                }
                recorder = AudioRecord(
                    primarySource,
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufSize
                )
                if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                    recorder.release()
                    sampleRate = 16000
                    val fallbackMin = AudioRecord.getMinBufferSize(
                        sampleRate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT
                    ).coerceAtLeast(3200)
                    recorder = AudioRecord(
                        MediaRecorder.AudioSource.MIC,
                        sampleRate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        fallbackMin * 2
                    )
                }

                if (hasRealSco) {
                    val scoInput = findBluetoothScoInput(audioMgr)
                    if (scoInput != null) {
                        recorder.preferredDevice = scoInput
                        usedWatchMic = true
                    }
                }

                val pcmOut = ByteArrayOutputStream()
                val samplesPerChunk = (sampleRate / 50).coerceAtLeast(160) // ~20ms
                val chunkBuf = ShortArray(samplesPerChunk)
                val byteBuf = ByteArray(samplesPerChunk * 2)

                recorder.startRecording()
                val startMs = System.currentTimeMillis()
                var speechStarted = false
                var speechMs = 0L
                var silenceMs = 0L
                var noiseRms = 120.0
                var maxRms = 0.0

                while (true) {
                    val elapsedMs = System.currentTimeMillis() - startMs
                    if (elapsedMs >= 6500L) break
                    if (!speechStarted && elapsedMs >= 4500L) break

                    val readSamples = recorder.read(chunkBuf, 0, chunkBuf.size)
                    if (readSamples <= 0) continue

                    val chunkMs = (readSamples * 1000L) / sampleRate
                    if (elapsedMs < 250L) {
                        continue // skip Bluetooth SCO setup click
                    }

                    var sumSq = 0.0
                    for (i in 0 until readSamples) {
                        val s = chunkBuf[i].toInt()
                        sumSq += (s * s).toDouble()
                        byteBuf[i * 2] = (s and 0xFF).toByte()
                        byteBuf[i * 2 + 1] = ((s shr 8) and 0xFF).toByte()
                    }
                    pcmOut.write(byteBuf, 0, readSamples * 2)

                    val rms = sqrt(sumSq / readSamples)
                    if (rms > maxRms) maxRms = rms
                    val threshold = maxOf(noiseRms * 2.2, 220.0).coerceAtMost(900.0)
                    if (rms >= threshold) {
                        speechMs += chunkMs
                        silenceMs = 0L
                        if (speechMs >= 120L) {
                            speechStarted = true
                        }
                    } else {
                        if (!speechStarted) {
                            noiseRms = 0.92 * noiseRms + 0.08 * minOf(rms, 260.0)
                        } else {
                            silenceMs += chunkMs
                            if (silenceMs >= 1100L) {
                                break
                            }
                        }
                    }
                }

                val pcmBytes = pcmOut.toByteArray()
                val wavBytes = encodeWav(pcmBytes, sampleRate)
                val durationMs = (pcmBytes.size / 2L) * 1000L / sampleRate
                runOnUiThread {
                    res.success(
                        mapOf(
                            "wav" to wavBytes,
                            "deviceName" to devName,
                            "usedWatchMic" to usedWatchMic,
                            "sampleRate" to sampleRate,
                            "durationMs" to durationMs.toInt(),
                            "gotSpeech" to speechStarted,
                            "peakRms" to maxRms.toInt()
                        )
                    )
                }
            } catch (e: Exception) {
                runOnUiThread { res.error("WATCH_AUDIO_ERROR", e.message, null) }
            } finally {
                try {
                    recorder?.stop()
                } catch (_: Exception) {
                }
                try {
                    recorder?.release()
                } catch (_: Exception) {
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && scoCommSet) {
                    try {
                        audioMgr.clearCommunicationDevice()
                    } catch (_: Exception) {
                    }
                } else if (scoLegacyStarted) {
                    try {
                        @Suppress("DEPRECATION")
                        audioMgr.isBluetoothScoOn = false
                        @Suppress("DEPRECATION")
                        audioMgr.stopBluetoothSco()
                    } catch (_: Exception) {
                    }
                }
                try {
                    audioMgr.mode = prevMode
                } catch (_: Exception) {
                }
                PulseMediaService.resumeKeepAliveAudio()
                WatchMicService.stop(this)
                isRecordingWatchAudio = false
            }
        }.start()
    }

    private fun encodeWav(pcm: ByteArray, sampleRate: Int): ByteArray {
        val totalDataLen = pcm.size + 36
        val byteRate = sampleRate * 2
        val out = ByteArray(44 + pcm.size)
        // RIFF header
        out[0] = 'R'.code.toByte(); out[1] = 'I'.code.toByte(); out[2] = 'F'.code.toByte(); out[3] = 'F'.code.toByte()
        out[4] = (totalDataLen and 0xff).toByte()
        out[5] = ((totalDataLen shr 8) and 0xff).toByte()
        out[6] = ((totalDataLen shr 16) and 0xff).toByte()
        out[7] = ((totalDataLen shr 24) and 0xff).toByte()
        out[8] = 'W'.code.toByte(); out[9] = 'A'.code.toByte(); out[10] = 'V'.code.toByte(); out[11] = 'E'.code.toByte()
        // fmt chunk
        out[12] = 'f'.code.toByte(); out[13] = 'm'.code.toByte(); out[14] = 't'.code.toByte(); out[15] = ' '.code.toByte()
        out[16] = 16; out[17] = 0; out[18] = 0; out[19] = 0 // Subchunk1Size = 16
        out[20] = 1; out[21] = 0 // PCM = 1
        out[22] = 1; out[23] = 0 // Mono = 1
        out[24] = (sampleRate and 0xff).toByte()
        out[25] = ((sampleRate shr 8) and 0xff).toByte()
        out[26] = ((sampleRate shr 16) and 0xff).toByte()
        out[27] = ((sampleRate shr 24) and 0xff).toByte()
        out[28] = (byteRate and 0xff).toByte()
        out[29] = ((byteRate shr 8) and 0xff).toByte()
        out[30] = ((byteRate shr 16) and 0xff).toByte()
        out[31] = ((byteRate shr 24) and 0xff).toByte()
        out[32] = 2; out[33] = 0 // BlockAlign = 2
        out[34] = 16; out[35] = 0 // BitsPerSample = 16
        // data chunk
        out[36] = 'd'.code.toByte(); out[37] = 'a'.code.toByte(); out[38] = 't'.code.toByte(); out[39] = 'a'.code.toByte()
        out[40] = (pcm.size and 0xff).toByte()
        out[41] = ((pcm.size shr 8) and 0xff).toByte()
        out[42] = ((pcm.size shr 16) and 0xff).toByte()
        out[43] = ((pcm.size shr 24) and 0xff).toByte()
        System.arraycopy(pcm, 0, out, 44, pcm.size)
        return out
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
