package com.khaos.khaos_pulse

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.MediaDescription
import android.media.MediaMetadata
import android.media.VolumeProvider
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.os.IBinder

class PulseMediaService : Service() {

    private var mediaSession: MediaSession? = null
    private var volumeProvider: VolumeProvider? = null
    private var keepAliveTrack: AudioTrack? = null
    private val audioTrackLock = Any()
    private var currentTitle: String = "KhaOS PC Hazır"
    private var currentArtist: String = "2× ⏮ Sesli Komut"
    private var currentPlaying: Boolean = true
    private var currentVolume: Int = 50

    companion object {
        private const val CHANNEL_ID = "khaos_media_bridge"
        private const val NOTIFICATION_ID = 1001

        const val ACTION_UPDATE_METADATA = "com.khaos.pulse.UPDATE_METADATA"
        const val EXTRA_TITLE = "title"
        const val EXTRA_ARTIST = "artist"
        const val EXTRA_PLAYING = "isPlaying"
        const val EXTRA_VOLUME = "volume"

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var watchVoiceTriggerEnabled: Boolean = true

        @Volatile
        var onCommand: ((String, Map<String, Any>) -> Unit)? = null

        @Volatile
        private var activeInstance: PulseMediaService? = null

        fun updateMetadata(title: String, artist: String, isPlaying: Boolean, volume: Int) {
            activeInstance?.applyMetadata(title, artist, isPlaying, volume)
        }

        fun updateStatusBanner(title: String, artist: String) {
            val inst = activeInstance ?: return
            inst.applyMetadata(title, artist, inst.currentPlaying, inst.currentVolume)
        }

        fun pauseKeepAliveAudio() {
            activeInstance?.stopKeepAliveAudio()
        }

        fun resumeKeepAliveAudio() {
            activeInstance?.startKeepAliveAudio()
        }
    }

    private var lastPrevTapMs: Long = 0L

    override fun onCreate() {
        super.onCreate()
        activeInstance = this
        isRunning = true
        createNotificationChannel()
        initMediaSession()
        startKeepAliveAudio()
        startForegroundWithNotification()
    }

    private fun startKeepAliveAudio() {
        Thread {
            synchronized(audioTrackLock) {
                if (!isRunning || keepAliveTrack != null) return@Thread
                try {
                    val sampleRate = 8000
                    val samples = ShortArray(8000) // 1s looping silence
                    val bytesLen = samples.size * 2
                    val minBytes = AudioTrack.getMinBufferSize(
                        sampleRate,
                        AudioFormat.CHANNEL_OUT_MONO,
                        AudioFormat.ENCODING_PCM_16BIT
                    ).coerceAtLeast(bytesLen)
                    val track = AudioTrack.Builder()
                        .setAudioAttributes(
                            AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_MEDIA)
                                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                                .build()
                        )
                        .setAudioFormat(
                            AudioFormat.Builder()
                                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                                .setSampleRate(sampleRate)
                                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                                .build()
                        )
                        .setTransferMode(AudioTrack.MODE_STATIC)
                        .setBufferSizeInBytes(maxOf(minBytes, bytesLen))
                        .build()
                    track.write(samples, 0, samples.size)
                    track.setLoopPoints(0, samples.size, -1)
                    track.setVolume(0f)
                    track.play()
                    keepAliveTrack = track
                } catch (_: Exception) {
                }
            }
        }.start()
    }

    private fun stopKeepAliveAudio() {
        synchronized(audioTrackLock) {
            val track = keepAliveTrack ?: return
            keepAliveTrack = null
            try {
                track.pause()
                track.flush()
                track.stop()
            } catch (_: Exception) {
            }
            try {
                track.release()
            } catch (_: Exception) {
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_UPDATE_METADATA) {
            val title = intent.getStringExtra(EXTRA_TITLE) ?: currentTitle
            val artist = intent.getStringExtra(EXTRA_ARTIST) ?: currentArtist
            val playing = intent.getBooleanExtra(EXTRA_PLAYING, currentPlaying)
            val vol = intent.getIntExtra(EXTRA_VOLUME, currentVolume)
            applyMetadata(title, artist, playing, vol)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        isRunning = false
        if (activeInstance === this) {
            activeInstance = null
        }
        stopKeepAliveAudio()
        mediaSession?.isActive = false
        mediaSession?.release()
        mediaSession = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val mgr = getSystemService(NotificationManager::class.java)
            val channel = NotificationChannel(
                CHANNEL_ID,
                "KhaOS Saat Medya Köprüsü",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Huawei Watch Fit 2 medya ve ses kontrol köprüsü"
                setShowBadge(false)
            }
            mgr.createNotificationChannel(channel)
        }
    }

    private fun initMediaSession() {
        val session = MediaSession(this, "KhaOSPulseMedia")
        session.setCallback(object : MediaSession.Callback() {
            override fun onPlay() {
                currentPlaying = true
                refreshSessionState()
                onCommand?.invoke("media.play_pause", emptyMap())
            }

            override fun onPause() {
                currentPlaying = false
                refreshSessionState()
                onCommand?.invoke("media.play_pause", emptyMap())
            }

            override fun onSkipToNext() {
                onCommand?.invoke("media.next", emptyMap())
            }

            override fun onSkipToPrevious() {
                val now = System.currentTimeMillis()
                if (watchVoiceTriggerEnabled && (now - lastPrevTapMs) <= 2200L) {
                    lastPrevTapMs = 0L
                    currentPlaying = true
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        WatchMicService.start(this@PulseMediaService)
                    }
                    applyMetadata("⌚ Dinliyor...", "Saate konuşun", true, currentVolume)
                    onCommand?.invoke("watch.voice_trigger", emptyMap())
                } else {
                    lastPrevTapMs = now
                    if (currentTitle == "KhaOS PC Hazır") {
                        applyMetadata("KhaOS PC Hazır", "⌚ 1 kez daha ⏮ bas → Dinle", true, currentVolume)
                    } else {
                        onCommand?.invoke("media.previous", emptyMap())
                    }
                }
            }

            override fun onStop() {
                currentPlaying = false
                refreshSessionState()
                onCommand?.invoke("media.stop", emptyMap())
            }
        })

        val provider = object : VolumeProvider(VOLUME_CONTROL_ABSOLUTE, 100, currentVolume) {
            override fun onAdjustVolume(direction: Int) {
                if (direction > 0) {
                    currentVolume = (currentVolume + 5).coerceIn(0, 100)
                    setCurrentVolume(currentVolume)
                    onCommand?.invoke("volume.up", mapOf("step" to 5))
                } else if (direction < 0) {
                    currentVolume = (currentVolume - 5).coerceIn(0, 100)
                    setCurrentVolume(currentVolume)
                    onCommand?.invoke("volume.down", mapOf("step" to 5))
                }
            }

            override fun onSetVolumeTo(volume: Int) {
                currentVolume = volume.coerceIn(0, 100)
                setCurrentVolume(currentVolume)
                onCommand?.invoke("volume.set", mapOf("level" to currentVolume))
            }
        }

        volumeProvider = provider
        session.setPlaybackToRemote(provider)
        session.setSessionActivity(createContentPendingIntent())
        session.setQueue(buildVirtualQueue())
        session.setQueueTitle("KhaOS PC")
        session.isActive = true
        mediaSession = session
        refreshSessionState()
    }

    private fun buildVirtualQueue(): List<MediaSession.QueueItem> {
        fun item(id: Long, title: String, subtitle: String): MediaSession.QueueItem {
            val desc = MediaDescription.Builder()
                .setMediaId("khaos-$id")
                .setTitle(title)
                .setSubtitle(subtitle)
                .build()
            return MediaSession.QueueItem(desc, id)
        }
        return listOf(
            item(0L, "Önceki / 2× Sesli Komut", "KhaOS PC"),
            item(1L, "KhaOS PC", "Aktif Medya Köprüsü"),
            item(2L, "Sonraki", "KhaOS PC"),
        )
    }

    private fun createContentPendingIntent(): PendingIntent {
        val launchIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        return PendingIntent.getActivity(
            this,
            0,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    private fun applyMetadata(title: String, artist: String, isPlaying: Boolean, volume: Int) {
        val cleanTitle = title.trim()
        if (cleanTitle.isBlank() || cleanTitle == "Medya oynatılmıyor") {
            currentTitle = "KhaOS PC Hazır"
            currentArtist = "2× ⏮ Sesli Komut"
            currentPlaying = true
        } else {
            currentTitle = cleanTitle
            currentArtist = artist.ifBlank { "PC Bağlı" }
            currentPlaying = isPlaying
        }
        currentVolume = volume.coerceIn(0, 100)
        volumeProvider?.currentVolume = currentVolume
        refreshSessionState()
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.notify(NOTIFICATION_ID, buildNotification())
    }

    private fun refreshSessionState() {
        val session = mediaSession ?: return
        val actions = PlaybackState.ACTION_PLAY or
            PlaybackState.ACTION_PAUSE or
            PlaybackState.ACTION_PLAY_PAUSE or
            PlaybackState.ACTION_SKIP_TO_NEXT or
            PlaybackState.ACTION_SKIP_TO_PREVIOUS or
            PlaybackState.ACTION_STOP

        val stateCode = if (currentPlaying) {
            PlaybackState.STATE_PLAYING
        } else {
            PlaybackState.STATE_PAUSED
        }

        val playbackState = PlaybackState.Builder()
            .setActions(actions)
            .setActiveQueueItemId(1L)
            .setState(stateCode, 0L, 1.0f)
            .build()
        session.setPlaybackState(playbackState)

        val metadata = MediaMetadata.Builder()
            .putString(MediaMetadata.METADATA_KEY_TITLE, currentTitle)
            .putString(MediaMetadata.METADATA_KEY_ARTIST, currentArtist)
            .putString(MediaMetadata.METADATA_KEY_ALBUM, "KhaOS PC")
            .putLong(MediaMetadata.METADATA_KEY_DURATION, 180_000L)
            .build()
        session.setMetadata(metadata)
    }

    private fun buildNotification(): Notification {
        val contentPending = createContentPendingIntent()

        val style = Notification.MediaStyle()
            .setMediaSession(mediaSession?.sessionToken)

        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle(currentTitle)
            .setContentText(currentArtist)
            .setSubText("KhaOS Watch Fit 2 Köprüsü")
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentIntent(contentPending)
            .setOngoing(true)
            .setStyle(style)
            .build()
    }

    private fun startForegroundWithNotification() {
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }
}
