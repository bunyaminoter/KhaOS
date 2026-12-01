package com.khaos.khaos_pulse

import android.Manifest
import android.app.Activity
import android.bluetooth.BluetoothManager
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.ContactsContract
import android.provider.Settings
import android.speech.RecognizerIntent
import android.util.Log
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import kotlin.math.sqrt

class MainActivity : FlutterActivity() {

    companion object {
        private const val TAG = "KhaOSWatch"
        private const val CHANNEL_NAME = "com.khaos.pulse/bridge"
        private const val REQ_SPEECH = 2001
        private const val REQ_NOTIF = 2002
        private const val REQ_CONTACTS = 2003
        private const val REQ_WATCH_VOICE = 2004
    }

    private data class ScoState(
        val usedWatch: Boolean,
        val alreadyOpen: Boolean,
        val deviceName: String
    )

    private var bridgeChannel: MethodChannel? = null
    private var pendingSpeechResult: MethodChannel.Result? = null
    private var pendingContactsResult: MethodChannel.Result? = null
    private var pendingWatchVoiceResult: MethodChannel.Result? = null
    private var pendingWatchIsConfirm: Boolean = false

    @Volatile
    private var isRecordingWatchAudio: Boolean = false

    private val scoLock = Any()
    private var scoActive: Boolean = false
    private var scoPrevMode: Int = AudioManager.MODE_NORMAL
    private var scoModeSet: Boolean = false
    private var scoCommSet: Boolean = false
    private var scoLegacyStarted: Boolean = false
    private var scoDeviceName: String = ""
    private val mainHandler = Handler(Looper.getMainLooper())
    private val scoWatchdog = Runnable { Thread { releaseWatchSco() }.start() }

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
                    if (PulseMediaService.isRunning) {
                        result.success(true)
                        return@setMethodCallHandler
                    }
                    try {
                        val intent = Intent(this, PulseMediaService::class.java)
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                            startForegroundService(intent)
                        } else {
                            startService(intent)
                        }
                        result.success(true)
                    } catch (_: Exception) {
                        result.success(false)
                    }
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
                    val bondedWatch = findBondedWatchName()
                    val needsPermission = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                        checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) !=
                        PackageManager.PERMISSION_GRANTED
                    Log.i(
                        TAG,
                        "getBluetoothWatchInfo connected=${dev != null} name=${dev?.productName} " +
                            "bondedWatch=$bondedWatch needsPerm=$needsPermission"
                    )
                    result.success(
                        mapOf(
                            "connected" to (dev != null),
                            "name" to (dev?.productName?.toString() ?: ""),
                            "bondedWatchName" to bondedWatch,
                            "needsPermission" to needsPermission
                        )
                    )
                }

                "openBluetoothSettings" -> {
                    try {
                        val intent = Intent(Settings.ACTION_BLUETOOTH_SETTINGS).apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        }
                        startActivity(intent)
                        result.success(true)
                    } catch (e: Exception) {
                        Log.w(TAG, "openBluetoothSettings failed: ${e.message}")
                        result.success(false)
                    }
                }

                "recordWatchAudio" -> {
                    if (pendingWatchVoiceResult != null || isRecordingWatchAudio) {
                        result.error("BUSY", "Saat mikrofonu kaydı zaten sürüyor.", null)
                        return@setMethodCallHandler
                    }
                    val isConfirmation = call.argument<Boolean>("isConfirmation") ?: false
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
                        startWatchAudioCapture(result, isConfirmation)
                    } else {
                        pendingWatchIsConfirm = isConfirmation
                        pendingWatchVoiceResult = result
                        requestPermissions(missing.toTypedArray(), REQ_WATCH_VOICE)
                    }
                }

                "endWatchAudioSession" -> {
                    Thread {
                        releaseWatchSco()
                        runOnUiThread { result.success(true) }
                    }.start()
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
            val isConfirm = pendingWatchIsConfirm
            pendingWatchVoiceResult = null
            pendingWatchIsConfirm = false
            if (res == null) return
            val hasMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            if (hasMic) {
                startWatchAudioCapture(res, isConfirm)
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
        }
    }

    private fun findBluetoothScoInput(audioMgr: AudioManager): AudioDeviceInfo? {
        val inputs = audioMgr.getDevices(AudioManager.GET_DEVICES_INPUTS)
            .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        return inputs.firstOrNull {
            val n = it.productName?.toString()?.lowercase() ?: ""
            n.contains("watch") || n.contains("huawei")
        }
    }

    private fun findBondedWatchName(): String {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return ""
        }
        return try {
            val btMgr = getSystemService(BLUETOOTH_SERVICE) as? BluetoothManager
            val bonded = btMgr?.adapter?.bondedDevices ?: return ""
            bonded.firstOrNull {
                val n = it.name?.lowercase() ?: ""
                n.contains("watch") || n.contains("huawei")
            }?.name ?: ""
        } catch (e: Exception) {
            Log.w(TAG, "findBondedWatchName failed: ${e.message}")
            ""
        }
    }

    private fun ensureWatchSco(audioMgr: AudioManager): ScoState {
        synchronized(scoLock) {
            mainHandler.removeCallbacks(scoWatchdog)
            mainHandler.postDelayed(scoWatchdog, 30_000L)

            val alreadyLatched = scoActive && if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioMgr.communicationDevice?.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
            } else {
                scoLegacyStarted
            }
            if (alreadyLatched) {
                Log.i(TAG, "ensureWatchSco alreadyLatched=true device=$scoDeviceName")
                return ScoState(
                    usedWatch = true,
                    alreadyOpen = true,
                    deviceName = scoDeviceName
                )
            }

            if (!scoActive) {
                scoPrevMode = audioMgr.mode
            }
            val targetDev = findBluetoothScoDevice(audioMgr)
            val scoInputHint = findBluetoothScoInput(audioMgr)
            val commScoCount = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioMgr.availableCommunicationDevices.count {
                    it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                }
            } else {
                0
            }
            Log.i(
                TAG,
                "ensureWatchSco target=${targetDev?.productName} commScoCount=$commScoCount " +
                    "scoInputHint=${scoInputHint?.productName}"
            )

            if (targetDev == null) {
                return ScoState(usedWatch = false, alreadyOpen = false, deviceName = "")
            }

            PulseMediaService.pauseKeepAliveAudio()
            var usedWatchMic = false
            try {
                audioMgr.mode = AudioManager.MODE_IN_COMMUNICATION
                scoModeSet = true
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    if (audioMgr.setCommunicationDevice(targetDev)) {
                        scoCommSet = true
                        val deadline = System.currentTimeMillis() + 2000L
                        while (System.currentTimeMillis() < deadline) {
                            val active = audioMgr.communicationDevice
                            if (active?.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
                                usedWatchMic = true
                                break
                            }
                            Thread.sleep(40)
                        }
                        if (usedWatchMic) Thread.sleep(250L)
                    }
                    Log.i(
                        TAG,
                        "ensureWatchSco settled active=${audioMgr.communicationDevice?.type} " +
                            "name=${audioMgr.communicationDevice?.productName} usedWatch=$usedWatchMic"
                    )
                } else {
                    @Suppress("DEPRECATION")
                    audioMgr.startBluetoothSco()
                    @Suppress("DEPRECATION")
                    audioMgr.isBluetoothScoOn = true
                    scoLegacyStarted = true
                    usedWatchMic = true
                    Thread.sleep(650)
                }
            } catch (e: Exception) {
                Log.w(TAG, "ensureWatchSco error: ${e.message}")
            }

            val devName = targetDev.productName?.toString() ?: ""
            if (usedWatchMic) {
                scoActive = true
                scoDeviceName = devName
            }
            return ScoState(
                usedWatch = usedWatchMic,
                alreadyOpen = false,
                deviceName = devName
            )
        }
    }

    private fun releaseWatchSco() {
        synchronized(scoLock) {
            mainHandler.removeCallbacks(scoWatchdog)
            val audioMgr = getSystemService(AUDIO_SERVICE) as AudioManager
            Log.i(TAG, "releaseWatchSco scoActive=$scoActive scoCommSet=$scoCommSet scoLegacy=$scoLegacyStarted")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && scoCommSet) {
                try {
                    audioMgr.clearCommunicationDevice()
                } catch (_: Exception) {
                }
                scoCommSet = false
            } else if (scoLegacyStarted) {
                try {
                    @Suppress("DEPRECATION")
                    audioMgr.isBluetoothScoOn = false
                    @Suppress("DEPRECATION")
                    audioMgr.stopBluetoothSco()
                } catch (_: Exception) {
                }
                scoLegacyStarted = false
            }
            if (scoModeSet) {
                try {
                    audioMgr.mode = scoPrevMode
                } catch (_: Exception) {
                }
                scoModeSet = false
            }
            scoActive = false
            scoDeviceName = ""
            PulseMediaService.resumeKeepAliveAudio()
            WatchMicService.stop(this)
        }
    }

    private fun startWatchAudioCapture(
        res: MethodChannel.Result,
        isConfirmation: Boolean = false
    ) {
        Thread {
            isRecordingWatchAudio = true
            val audioMgr = getSystemService(AUDIO_SERVICE) as AudioManager
            var recorder: AudioRecord? = null
            var usedWatchMic = false

            try {
                val sco = ensureWatchSco(audioMgr)
                usedWatchMic = sco.usedWatch
                val devName = sco.deviceName
                WatchMicService.start(this)

                if (usedWatchMic) {
                    PulseMediaService.updateStatusBanner(
                        if (isConfirmation) "❓ Onay bekleniyor..." else "⌚ Dinliyor...",
                        "Saate konuşun"
                    )
                } else {
                    PulseMediaService.updateStatusBanner("🎤 Dinliyor...", "Konuşun")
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

                val scoInput = findBluetoothScoInput(audioMgr)
                if (usedWatchMic && scoInput != null) {
                    usedWatchMic = recorder.setPreferredDevice(scoInput)
                }

                val pcmOut = ByteArrayOutputStream()
                val samplesPerChunk = (sampleRate / 50).coerceAtLeast(160) // ~20ms
                val chunkBuf = ShortArray(samplesPerChunk)
                val byteBuf = ByteArray(samplesPerChunk * 2)

                val skipClickMs = if (sco.alreadyOpen) 80L else 250L
                val maxRecordMs = if (isConfirmation) 4500L else 6500L
                val noSpeechMs = if (isConfirmation) 4000L else 4500L
                val silenceStopMs = if (isConfirmation) 750L else 1000L

                recorder.startRecording()
                if (usedWatchMic) {
                    val routeDeadline = System.currentTimeMillis() + 500L
                    while (recorder.routedDevice?.type != AudioDeviceInfo.TYPE_BLUETOOTH_SCO &&
                        System.currentTimeMillis() < routeDeadline
                    ) {
                        Thread.sleep(25L)
                    }
                    usedWatchMic = recorder.routedDevice?.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                    if (!usedWatchMic) Log.w(TAG, "AudioRecord did not route to watch microphone")
                }
                val startMs = System.currentTimeMillis()
                var speechStarted = false
                var speechMs = 0L
                var silenceMs = 0L
                var noiseRms = 120.0
                var maxRms = 0.0

                while (true) {
                    val elapsedMs = System.currentTimeMillis() - startMs
                    if (elapsedMs >= maxRecordMs) break
                    if (!speechStarted && elapsedMs >= noSpeechMs) break

                    val readSamples = recorder.read(chunkBuf, 0, chunkBuf.size)
                    if (readSamples <= 0) continue

                    val chunkMs = (readSamples * 1000L) / sampleRate
                    if (elapsedMs < skipClickMs) {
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
                            if (silenceMs >= silenceStopMs) {
                                break
                            }
                        }
                    }
                }

                val pcmBytes = pcmOut.toByteArray()
                val wavBytes = encodeWav(pcmBytes, sampleRate)
                val durationMs = (pcmBytes.size / 2L) * 1000L / sampleRate
                Log.i(
                    TAG,
                    "startWatchAudioCapture done usedWatchMic=$usedWatchMic " +
                        "durationMs=$durationMs gotSpeech=$speechStarted peakRms=${maxRms.toInt()}"
                )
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
                isRecordingWatchAudio = false
                releaseWatchSco()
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
        releaseWatchSco()
        super.onDestroy()
    }
}
