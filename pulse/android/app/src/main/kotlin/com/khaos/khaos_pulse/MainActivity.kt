package com.khaos.khaos_pulse

import android.Manifest
import android.app.Activity
import android.bluetooth.BluetoothManager
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.ContactsContract
import android.provider.Settings
import android.speech.RecognizerIntent
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.sin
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

    private data class ParsedWav(
        val sampleRate: Int,
        val channels: Int,
        val pcm: ByteArray
    )

    private var bridgeChannel: MethodChannel? = null
    private var pendingSpeechResult: MethodChannel.Result? = null
    private var pendingContactsResult: MethodChannel.Result? = null
    private var pendingWatchVoiceResult: MethodChannel.Result? = null
    private var pendingWatchKeepSco: Boolean = false
    private var pendingWatchIsConfirm: Boolean = false

    @Volatile
    private var isRecordingWatchAudio: Boolean = false

    private var tts: TextToSpeech? = null

    @Volatile
    private var ttsReady: Boolean = false
    private val ttsLatches = ConcurrentHashMap<String, CountDownLatch>()
    private val ttsSuccess = ConcurrentHashMap<String, Boolean>()

    private val scoLock = Any()
    private var scoActive: Boolean = false
    private var scoPrevMode: Int = AudioManager.MODE_NORMAL
    private var scoCommSet: Boolean = false
    private var scoLegacyStarted: Boolean = false
    private var scoDeviceName: String = ""
    private val mainHandler = Handler(Looper.getMainLooper())
    private val scoWatchdog = Runnable { Thread { releaseWatchSco() }.start() }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        initWatchTts()
        KhaosCallService.registerAccount(this)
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
                            "bondedWatch=$bondedWatch ttsReady=$ttsReady needsPerm=$needsPermission"
                    )
                    result.success(
                        mapOf(
                            "connected" to (dev != null),
                            "name" to (dev?.productName?.toString() ?: ""),
                            "bondedWatchName" to bondedWatch,
                            "needsPermission" to needsPermission,
                            "ttsReady" to ttsReady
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
                    val keepScoOpen = call.argument<Boolean>("keepScoOpen") ?: false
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
                        startWatchAudioCapture(result, keepScoOpen, isConfirmation)
                    } else {
                        pendingWatchKeepSco = keepScoOpen
                        pendingWatchIsConfirm = isConfirmation
                        pendingWatchVoiceResult = result
                        requestPermissions(missing.toTypedArray(), REQ_WATCH_VOICE)
                    }
                }

                "speakOnWatch" -> {
                    val text = call.argument<String>("text")?.trim() ?: ""
                    val keepScoOpen = call.argument<Boolean>("keepScoOpen") ?: false
                    val playReadyBeep = call.argument<Boolean>("playReadyBeep") ?: false
                    speakTextOnWatch(text, keepScoOpen, playReadyBeep, result)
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
            val keepSco = pendingWatchKeepSco
            val isConfirm = pendingWatchIsConfirm
            pendingWatchVoiceResult = null
            pendingWatchKeepSco = false
            pendingWatchIsConfirm = false
            if (res == null) return
            val hasMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            if (hasMic) {
                startWatchAudioCapture(res, keepSco, isConfirm)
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

    private fun findBluetoothScoOutput(audioMgr: AudioManager): AudioDeviceInfo? {
        val outputs = audioMgr.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        return outputs.firstOrNull {
            val n = it.productName?.toString()?.lowercase() ?: ""
            n.contains("watch") || n.contains("huawei")
        } ?: outputs.firstOrNull()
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

    private fun initWatchTts() {
        if (tts != null) return
        try {
            var engine: TextToSpeech? = null
            engine = TextToSpeech(applicationContext) { status ->
                Log.i(TAG, "initWatchTts callback status=$status")
                if (status == TextToSpeech.SUCCESS) {
                    val inst = engine ?: return@TextToSpeech
                    val trRes = inst.setLanguage(Locale.forLanguageTag("tr-TR"))
                    if (trRes == TextToSpeech.LANG_MISSING_DATA ||
                        trRes == TextToSpeech.LANG_NOT_SUPPORTED
                    ) {
                        inst.language = Locale.getDefault()
                    }
                    inst.setSpeechRate(1.08f)
                    inst.setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build()
                    )
                    inst.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(utteranceId: String?) {}

                        override fun onDone(utteranceId: String?) {
                            if (utteranceId != null) {
                                ttsSuccess[utteranceId] = true
                                ttsLatches.remove(utteranceId)?.countDown()
                            }
                        }

                        @Deprecated("Deprecated in Java")
                        override fun onError(utteranceId: String?) {
                            if (utteranceId != null) {
                                ttsSuccess[utteranceId] = false
                                ttsLatches.remove(utteranceId)?.countDown()
                            }
                        }

                        override fun onError(utteranceId: String?, errorCode: Int) {
                            if (utteranceId != null) {
                                ttsSuccess[utteranceId] = false
                                ttsLatches.remove(utteranceId)?.countDown()
                            }
                        }
                    })
                    ttsReady = true
                    Log.i(TAG, "initWatchTts ready=true trRes=$trRes")
                } else {
                    Log.w(TAG, "initWatchTts failed status=$status")
                }
            }
            tts = engine
        } catch (e: Exception) {
            Log.w(TAG, "initWatchTts exception: ${e.message}")
            ttsReady = false
        }
    }

    private fun ensureWatchSco(audioMgr: AudioManager): ScoState {
        synchronized(scoLock) {
            mainHandler.removeCallbacks(scoWatchdog)
            mainHandler.postDelayed(scoWatchdog, 30_000L)

            val alreadyLatched = scoActive && (
                (KhaosCallService.activeConnection != null && KhaosCallService.bluetoothRouteActive) ||
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                        audioMgr.communicationDevice?.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                    } else {
                        scoLegacyStarted
                    }
                )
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
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            ) {
                WatchMicService.start(this)
            }
            PulseMediaService.pauseKeepAliveAudio()

            var targetDev = findBluetoothScoDevice(audioMgr)
            var scoInputHint = findBluetoothScoInput(audioMgr)
            var commScoCount = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioMgr.availableCommunicationDevices.count {
                    it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                }
            } else {
                0
            }
            var hasRealSco = (commScoCount > 0) || (scoInputHint != null) || KhaosCallService.bluetoothRouteActive
            Log.i(
                TAG,
                "ensureWatchSco target=${targetDev?.productName} commScoCount=$commScoCount " +
                    "scoInputHint=${scoInputHint?.productName} hasRealSco=$hasRealSco"
            )

            if (!hasRealSco && findBondedWatchName().isNotEmpty()) {
                Log.i(TAG, "ensureWatchSco no active SCO yet, trying KhaosCallService VoIP session")
                val started = KhaosCallService.startCallSession(this)
                if (started) {
                    val waitDeadline = System.currentTimeMillis() + 1800L
                    while (System.currentTimeMillis() < waitDeadline) {
                        targetDev = findBluetoothScoDevice(audioMgr)
                        scoInputHint = findBluetoothScoInput(audioMgr)
                        commScoCount = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                            audioMgr.availableCommunicationDevices.count {
                                it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                            }
                        } else {
                            0
                        }
                        if (commScoCount > 0 || scoInputHint != null || KhaosCallService.bluetoothRouteActive) {
                            break
                        }
                        Thread.sleep(150)
                    }
                    hasRealSco = (commScoCount > 0) || (scoInputHint != null) || KhaosCallService.bluetoothRouteActive
                    Log.i(
                        TAG,
                        "ensureWatchSco after KhaosCallService target=${targetDev?.productName} " +
                            "commScoCount=$commScoCount btRoute=${KhaosCallService.bluetoothRouteActive} hasRealSco=$hasRealSco"
                    )
                }
            }

            if (!hasRealSco) {
                KhaosCallService.endCallSession()
                try {
                    audioMgr.mode = AudioManager.MODE_NORMAL
                } catch (_: Exception) {
                }
                return ScoState(usedWatch = false, alreadyOpen = false, deviceName = "")
            }

            var usedWatchMic = false
            try {
                if (KhaosCallService.activeConnection != null && KhaosCallService.bluetoothRouteActive) {
                    // Let Telecom own Bluetooth SCO route without fighting setCommunicationDevice
                    Thread.sleep(250L)
                    usedWatchMic = true
                    Log.i(TAG, "ensureWatchSco settled via Telecom bluetoothRouteActive=true")
                } else {
                    audioMgr.mode = AudioManager.MODE_IN_COMMUNICATION
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                        if (targetDev != null && audioMgr.setCommunicationDevice(targetDev)) {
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
                            if (usedWatchMic) {
                                Thread.sleep(250L)
                            }
                        }
                        Log.i(
                            TAG,
                            "ensureWatchSco settled active=${audioMgr.communicationDevice?.type} " +
                                "name=${audioMgr.communicationDevice?.productName} usedWatch=$usedWatchMic"
                        )
                    } else if (targetDev != null) {
                        @Suppress("DEPRECATION")
                        audioMgr.startBluetoothSco()
                        @Suppress("DEPRECATION")
                        audioMgr.isBluetoothScoOn = true
                        scoLegacyStarted = true
                        usedWatchMic = true
                        Thread.sleep(650)
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "ensureWatchSco error: ${e.message}")
            }

            val devName = targetDev?.productName?.toString()
                ?: KhaosCallService.activeBtName.takeIf { it.isNotEmpty() }
                ?: ""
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
            KhaosCallService.endCallSession()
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
            if (scoActive) {
                try {
                    audioMgr.mode = scoPrevMode
                } catch (_: Exception) {
                }
                scoActive = false
                scoDeviceName = ""
            }
            PulseMediaService.resumeKeepAliveAudio()
            WatchMicService.stop(this)
        }
    }

    private fun startWatchAudioCapture(
        res: MethodChannel.Result,
        keepScoOpen: Boolean = false,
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
                    recorder.preferredDevice = scoInput
                    usedWatchMic = true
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
                    "startWatchAudioCapture done usedWatchMic=$usedWatchMic ttsReady=$ttsReady " +
                        "durationMs=$durationMs gotSpeech=$speechStarted peakRms=${maxRms.toInt()}"
                )
                runOnUiThread {
                    res.success(
                        mapOf(
                            "wav" to wavBytes,
                            "deviceName" to devName,
                            "usedWatchMic" to usedWatchMic,
                            "ttsReady" to ttsReady,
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
                if (!keepScoOpen || !usedWatchMic) {
                    releaseWatchSco()
                }
            }
        }.start()
    }

    private fun speakTextOnWatch(
        text: String,
        keepScoOpen: Boolean,
        playReadyBeep: Boolean,
        res: MethodChannel.Result
    ) {
        Thread {
            if (text.isBlank()) {
                if (!keepScoOpen) releaseWatchSco()
                runOnUiThread { res.success(false) }
                return@Thread
            }
            val audioMgr = getSystemService(AUDIO_SERVICE) as AudioManager
            var tempFile: File? = null
            var spoken = false

            try {
                val sco = ensureWatchSco(audioMgr)
                if (!sco.usedWatch) {
                    Log.w(TAG, "speakTextOnWatch aborted: usedWatch=false")
                    if (!keepScoOpen) releaseWatchSco()
                    runOnUiThread { res.success(false) }
                    return@Thread
                }

                PulseMediaService.updateStatusBanner("🔊 Konuşuyor...", text.take(40))
                val engine = tts
                Log.i(TAG, "speakTextOnWatch start ttsReady=$ttsReady len=${text.length} beep=$playReadyBeep")
                if (engine != null && ttsReady) {
                    val uttId = "watch_tts_${System.nanoTime()}"
                    tempFile = File(cacheDir, "$uttId.wav")
                    val latch = CountDownLatch(1)
                    ttsLatches[uttId] = latch

                    val synthStatus = engine.synthesizeToFile(text, Bundle(), tempFile, uttId)
                    if (synthStatus == TextToSpeech.SUCCESS) {
                        val completed = latch.await(4000L, TimeUnit.MILLISECONDS)
                        val ok = ttsSuccess.remove(uttId) ?: false
                        ttsLatches.remove(uttId)
                        Log.i(TAG, "speakTextOnWatch synth completed=$completed ok=$ok fileLen=${tempFile.length()}")
                        if (completed && ok && tempFile.exists() && tempFile.length() > 44L) {
                            val parsed = parseWav(tempFile.readBytes())
                            if (parsed != null && parsed.pcm.isNotEmpty()) {
                                Log.i(
                                    TAG,
                                    "speakTextOnWatch parsed sr=${parsed.sampleRate} ch=${parsed.channels} pcm=${parsed.pcm.size}"
                                )
                                spoken = playPcmOnSco(
                                    audioMgr = audioMgr,
                                    sampleRate = parsed.sampleRate,
                                    channels = parsed.channels,
                                    pcm = parsed.pcm,
                                    playReadyBeep = playReadyBeep
                                )
                            }
                        }
                    } else {
                        Log.w(TAG, "speakTextOnWatch synthesizeToFile status=$synthStatus")
                        ttsLatches.remove(uttId)
                    }

                    if (!spoken) {
                        Log.w(TAG, "speakTextOnWatch falling back to engine.speak")
                        val fallbackId = "watch_fb_${System.nanoTime()}"
                        val fbLatch = CountDownLatch(1)
                        ttsLatches[fallbackId] = fbLatch
                        val params = Bundle().apply {
                            putInt(
                                TextToSpeech.Engine.KEY_PARAM_STREAM,
                                AudioManager.STREAM_VOICE_CALL
                            )
                        }
                        val status = engine.speak(text, TextToSpeech.QUEUE_FLUSH, params, fallbackId)
                        if (status == TextToSpeech.SUCCESS) {
                            fbLatch.await(5000L, TimeUnit.MILLISECONDS)
                            spoken = ttsSuccess.remove(fallbackId) ?: true
                            if (playReadyBeep) {
                                playPcmOnSco(
                                    audioMgr = audioMgr,
                                    sampleRate = 16000,
                                    channels = 1,
                                    pcm = ByteArray(0),
                                    playReadyBeep = true
                                )
                            }
                        } else {
                            ttsLatches.remove(fallbackId)
                        }
                    }
                }
            } catch (_: Exception) {
                spoken = false
            } finally {
                try {
                    tempFile?.delete()
                } catch (_: Exception) {
                }
                if (!keepScoOpen) {
                    releaseWatchSco()
                }
            }
            runOnUiThread { res.success(spoken) }
        }.start()
    }

    private fun playPcmOnSco(
        audioMgr: AudioManager,
        sampleRate: Int,
        channels: Int,
        pcm: ByteArray,
        playReadyBeep: Boolean
    ): Boolean {
        val channelMask = if (channels <= 1) {
            AudioFormat.CHANNEL_OUT_MONO
        } else {
            AudioFormat.CHANNEL_OUT_STEREO
        }
        val frameBytes = channels.coerceAtLeast(1) * 2
        val minBuf = AudioTrack.getMinBufferSize(
            sampleRate,
            channelMask,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuf <= 0) return false

        val out = ByteArrayOutputStream()
        // Lead-in silence so BT SCO DAC does not clip the first syllable
        val leadSilenceFrames = (sampleRate * 140) / 1000
        out.write(ByteArray(leadSilenceFrames * frameBytes))
        if (pcm.isNotEmpty()) {
            out.write(pcm)
        }
        if (playReadyBeep) {
            val preGapFrames = (sampleRate * 90) / 1000
            out.write(ByteArray(preGapFrames * frameBytes))
            out.write(generateSoftBeepPcm(sampleRate, channels, freqHz = 980.0, durationMs = 80, amp = 5500))
            val postGapFrames = (sampleRate * 100) / 1000
            out.write(ByteArray(postGapFrames * frameBytes))
        }

        val allPcm = out.toByteArray()
        if (allPcm.isEmpty()) return false
        val totalFrames = allPcm.size / frameBytes
        val expectedDurationMs = (totalFrames * 1000L) / sampleRate
        val bufBytes = maxOf(minBuf * 2, frameBytes * 1024)

        var track: AudioTrack? = null
        return try {
            track = AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(sampleRate)
                        .setChannelMask(channelMask)
                        .build()
                )
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(bufBytes)
                .build()

            val scoOut = findBluetoothScoOutput(audioMgr)
            if (scoOut != null) {
                track.preferredDevice = scoOut
            }
            Log.i(
                TAG,
                "playPcmOnSco sr=$sampleRate ch=$channels totalFrames=$totalFrames " +
                    "expectedMs=$expectedDurationMs scoOut=${scoOut?.productName}"
            )

            track.play()
            var offset = 0
            while (offset < allPcm.size) {
                val chunk = minOf(4096, allPcm.size - offset)
                val written = track.write(allPcm, offset, chunk)
                if (written <= 0) break
                offset += written
            }

            val deadline = System.currentTimeMillis() + expectedDurationMs + 900L
            while (System.currentTimeMillis() < deadline) {
                val playedFrames = track.playbackHeadPosition.toLong() and 0xFFFFFFFFL
                if (playedFrames >= totalFrames) break
                Thread.sleep(25)
            }
            Log.i(
                TAG,
                "playPcmOnSco finished playedFrames=${track.playbackHeadPosition.toLong() and 0xFFFFFFFFL} / $totalFrames"
            )
            Thread.sleep(120L)
            true
        } catch (e: Exception) {
            Log.w(TAG, "playPcmOnSco exception: ${e.message}")
            false
        } finally {
            try {
                track?.pause()
                track?.flush()
                track?.stop()
            } catch (_: Exception) {
            }
            try {
                track?.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun generateSoftBeepPcm(
        sampleRate: Int,
        channels: Int,
        freqHz: Double,
        durationMs: Int,
        amp: Int
    ): ByteArray {
        val totalSamples = (sampleRate * durationMs) / 1000
        val fadeSamples = ((sampleRate * 10) / 1000).coerceAtLeast(1)
        val chCount = channels.coerceAtLeast(1)
        val buf = ByteArray(totalSamples * chCount * 2)
        for (i in 0 until totalSamples) {
            var env = 1.0
            if (i < fadeSamples) {
                env = i.toDouble() / fadeSamples
            } else if (i > totalSamples - fadeSamples) {
                env = (totalSamples - i).toDouble().coerceAtLeast(0.0) / fadeSamples
            }
            val sampleVal = (sin(2.0 * PI * freqHz * i / sampleRate) * amp * env).toInt()
                .coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
            val lo = (sampleVal and 0xFF).toByte()
            val hi = ((sampleVal shr 8) and 0xFF).toByte()
            val base = i * chCount * 2
            for (c in 0 until chCount) {
                buf[base + c * 2] = lo
                buf[base + c * 2 + 1] = hi
            }
        }
        return buf
    }

    private fun parseWav(bytes: ByteArray): ParsedWav? {
        if (bytes.size < 44) return null
        fun readU16(off: Int): Int =
            (bytes[off].toInt() and 0xFF) or ((bytes[off + 1].toInt() and 0xFF) shl 8)
        fun readU32(off: Int): Int =
            (bytes[off].toInt() and 0xFF) or
                ((bytes[off + 1].toInt() and 0xFF) shl 8) or
                ((bytes[off + 2].toInt() and 0xFF) shl 16) or
                ((bytes[off + 3].toInt() and 0xFF) shl 24)

        val riff = String(bytes, 0, 4, Charsets.US_ASCII)
        val wave = String(bytes, 8, 4, Charsets.US_ASCII)
        if (riff != "RIFF" || wave != "WAVE") return null

        var audioFormat = 1
        var channels = 1
        var sampleRate = 16000
        var bitsPerSample = 16
        var dataStart = -1
        var dataSize = 0
        var pos = 12

        while (pos + 8 <= bytes.size) {
            val id = String(bytes, pos, 4, Charsets.US_ASCII)
            val chunkSize = readU32(pos + 4).coerceAtLeast(0)
            val payloadPos = pos + 8
            if (payloadPos > bytes.size) break

            if (id == "fmt " && payloadPos + 16 <= bytes.size) {
                audioFormat = readU16(payloadPos)
                channels = readU16(payloadPos + 2)
                sampleRate = readU32(payloadPos + 4)
                bitsPerSample = readU16(payloadPos + 14)
            } else if (id == "data") {
                dataStart = payloadPos
                dataSize = minOf(chunkSize, bytes.size - payloadPos)
                break
            }
            pos = payloadPos + chunkSize + (chunkSize and 1)
        }

        if (audioFormat != 1 || bitsPerSample != 16 || dataStart < 0 || dataSize <= 0) {
            return null
        }
        val pcm = bytes.copyOfRange(dataStart, dataStart + dataSize)
        return ParsedWav(sampleRate = sampleRate, channels = channels, pcm = pcm)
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
        try {
            tts?.stop()
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
        ttsReady = false
        releaseWatchSco()
        super.onDestroy()
    }
}
