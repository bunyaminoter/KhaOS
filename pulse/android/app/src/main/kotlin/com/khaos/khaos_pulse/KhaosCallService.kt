package com.khaos.khaos_pulse

import android.bluetooth.BluetoothDevice
import android.content.ComponentName
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.telecom.CallAudioState
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class KhaosCallService : ConnectionService() {

    companion object {
        private const val TAG = "KhaOSWatch"
        private const val ACCOUNT_ID = "khaos_watch_voice"

        @Volatile
        var activeConnection: KhaosVoiceConnection? = null

        @Volatile
        var bluetoothRouteActive: Boolean = false

        @Volatile
        var activeBtName: String = ""

        @Volatile
        private var startLatch: CountDownLatch? = null

        fun accountHandle(context: Context): PhoneAccountHandle =
            PhoneAccountHandle(
                ComponentName(context.applicationContext, KhaosCallService::class.java),
                ACCOUNT_ID
            )

        fun registerAccount(context: Context) {
            try {
                val mgr = context.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager ?: return
                val handle = accountHandle(context)
                val account = PhoneAccount.builder(handle, "KhaOS")
                    .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED)
                    .build()
                mgr.registerPhoneAccount(account)
                Log.i(TAG, "KhaosCallService PhoneAccount registered")
            } catch (e: Exception) {
                Log.w(TAG, "registerAccount failed: ${e.message}")
            }
        }

        fun startCallSession(context: Context): Boolean {
            if (activeConnection != null) {
                return true
            }
            registerAccount(context)
            return try {
                val mgr = context.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager
                    ?: return false
                val latch = CountDownLatch(1)
                startLatch = latch
                val extras = Bundle().apply {
                    putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, accountHandle(context))
                }
                mgr.placeCall(Uri.fromParts("tel", "khaos", null), extras)
                val signaled = latch.await(1500L, TimeUnit.MILLISECONDS)
                Log.i(TAG, "startCallSession signaled=$signaled active=${activeConnection != null}")
                activeConnection != null
            } catch (e: SecurityException) {
                Log.w(TAG, "startCallSession SecurityException: ${e.message}")
                startLatch?.countDown()
                false
            } catch (e: Exception) {
                Log.w(TAG, "startCallSession failed: ${e.message}")
                startLatch?.countDown()
                false
            }
        }

        fun endCallSession() {
            val conn = activeConnection
            activeConnection = null
            bluetoothRouteActive = false
            activeBtName = ""
            if (conn != null) {
                try {
                    conn.setDisconnected(DisconnectCause(DisconnectCause.LOCAL))
                } catch (_: Exception) {
                }
                try {
                    conn.destroy()
                } catch (_: Exception) {
                }
                Log.i(TAG, "endCallSession destroyed connection")
            }
        }
    }

    override fun onCreateOutgoingConnection(
        connectionManagerPhoneAccount: PhoneAccountHandle?,
        request: ConnectionRequest?
    ): Connection {
        val conn = KhaosVoiceConnection()
        activeConnection = conn
        conn.setActive()
        startLatch?.countDown()
        Log.i(TAG, "KhaosCallService onCreateOutgoingConnection active")
        return conn
    }

    override fun onCreateOutgoingConnectionFailed(
        connectionManagerPhoneAccount: PhoneAccountHandle?,
        request: ConnectionRequest?
    ) {
        Log.w(TAG, "KhaosCallService onCreateOutgoingConnectionFailed")
        startLatch?.countDown()
    }

    class KhaosVoiceConnection : Connection() {
        private var lastBtReqMs: Long = 0L

        init {
            connectionProperties = PROPERTY_SELF_MANAGED
            audioModeIsVoip = true
        }

        private fun safeBtName(dev: BluetoothDevice?): String {
            if (dev == null) return ""
            return try {
                dev.name ?: dev.address ?: ""
            } catch (_: SecurityException) {
                ""
            }
        }

        @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
        override fun onCallAudioStateChanged(state: CallAudioState?) {
            super.onCallAudioStateChanged(state)
            if (state == null) return
            val supportedNames = state.supportedBluetoothDevices.map { safeBtName(it) }
            val activeName = safeBtName(state.activeBluetoothDevice)
            Log.i(
                TAG,
                "Telecom audioState route=${state.route} activeBt=$activeName supportedBt=$supportedNames"
            )
            bluetoothRouteActive = (state.route == CallAudioState.ROUTE_BLUETOOTH)
            activeBtName = activeName

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                val target = state.supportedBluetoothDevices.firstOrNull {
                    val n = safeBtName(it).lowercase()
                    n.contains("watch") || n.contains("huawei")
                } ?: state.supportedBluetoothDevices.firstOrNull()
                val now = System.currentTimeMillis()
                val needRoute = target != null &&
                    (state.route != CallAudioState.ROUTE_BLUETOOTH ||
                        state.activeBluetoothDevice?.address != target.address)
                if (needRoute && (now - lastBtReqMs) >= 600L) {
                    lastBtReqMs = now
                    try {
                        requestBluetoothAudio(target!!)
                        Log.i(TAG, "Telecom requestBluetoothAudio target=${safeBtName(target)}")
                    } catch (e: Exception) {
                        Log.w(TAG, "requestBluetoothAudio failed: ${e.message}")
                    }
                }
            }
        }

        override fun onDisconnect() {
            activeConnection = null
            bluetoothRouteActive = false
            activeBtName = ""
            setDisconnected(DisconnectCause(DisconnectCause.LOCAL))
            destroy()
        }

        override fun onAbort() {
            activeConnection = null
            bluetoothRouteActive = false
            activeBtName = ""
            setDisconnected(DisconnectCause(DisconnectCause.CANCELED))
            destroy()
        }
    }
}
