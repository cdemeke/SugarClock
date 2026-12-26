package com.sugarclock.companion.core

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.ParcelUuid
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CancellableContinuation
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import java.util.UUID
import kotlin.coroutines.coroutineContext
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.math.abs

data class DiscoveredBleDevice(
    val id: String,
    val name: String,
    val rssi: Int?,
) {
    val proximityLabel: String
        get() = when {
            rssi == null -> "Tap to pair"
            rssi >= -60 -> "Right next to you · Tap to pair"
            rssi >= -75 -> "Nearby · Tap to pair"
            else -> "Further away · Tap to pair"
        }

    val proximityShortLabel: String
        get() = when {
            rssi == null -> "Nearby"
            rssi >= -60 -> "Right next to you"
            rssi >= -75 -> "Nearby"
            else -> "Further away"
        }
}

interface ClockConnectionTransport : ClockTransport {
    var operationTimeoutMs: Long
    val connectedFlow: StateFlow<Boolean>
    val poweredOnFlow: StateFlow<Boolean>
    val scanningFlow: StateFlow<Boolean>
    val devicesFlow: StateFlow<List<DiscoveredBleDevice>>
    val stateFlow: StateFlow<String>
    val connected: Boolean get() = connectedFlow.value
    val isPoweredOn: Boolean get() = poweredOnFlow.value
    val availabilityMessage: String get() = stateFlow.value
    val needsPermissions: Boolean get() = false
    fun refreshRadioState() {}
    fun scan() {}
    fun stopScan() {}
    suspend fun connect(id: String)
}

/**
 * Production Android Bluetooth LE GATT transport implementing SugarClock BLE protocol v1.
 * Never falls back to a mock. Uses standard Android LE Secure Connections bonding (passkey).
 */
@SuppressLint("MissingPermission")
class AndroidBluetoothTransport(
    private val context: Context?,
    private val enableRadio: Boolean = true,
) : ClockConnectionTransport {
    companion object {
        val SERVICE_UUID: UUID = UUID.fromString(CompanionSpec.ProtocolConstants.SERVICE_UUID)
        val REQUEST_UUID: UUID = UUID.fromString(CompanionSpec.ProtocolConstants.REQUEST_UUID)
        val RESPONSE_UUID: UUID = UUID.fromString(CompanionSpec.ProtocolConstants.RESPONSE_UUID)

        private val SUBSCRIPTION_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        fun requiredPermissions(): Array<String> = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
        } else {
            arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val bluetoothManager: BluetoothManager? =
        if (enableRadio) context?.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager else null
    private val adapter: BluetoothAdapter? get() = bluetoothManager?.adapter

    private val _devices = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
    override val devicesFlow: StateFlow<List<DiscoveredBleDevice>> = _devices.asStateFlow()

    private val _state = MutableStateFlow(
        if (enableRadio) "Starting Bluetooth" else "Preview · Bluetooth disabled"
    )
    override val stateFlow: StateFlow<String> = _state.asStateFlow()

    private val _connected = MutableStateFlow(false)
    override val connectedFlow: StateFlow<Boolean> = _connected.asStateFlow()

    private val _poweredOn = MutableStateFlow(false)
    override val poweredOnFlow: StateFlow<Boolean> = _poweredOn.asStateFlow()

    private val _scanning = MutableStateFlow(false)
    override val scanningFlow: StateFlow<Boolean> = _scanning.asStateFlow()

    override var operationTimeoutMs: Long = 45_000L

    private var negotiatedMtu: Int = 23
    override val packetLimit: Int get() = minOf(180, (negotiatedMtu - 3).coerceAtLeast(20))

    private val discoveredMap = LinkedHashMap<String, BluetoothDevice>()
    private val advertisedNames = LinkedHashMap<String, String>()
    private val rssiByDevice = LinkedHashMap<String, Int>()

    private var preparing = false
    private val lifecycle = ConnectionLifecycle()
    private var gatt: BluetoothGatt? = null
    private var requestChar: BluetoothGattCharacteristic? = null
    private var responseChar: BluetoothGattCharacteristic? = null

    private var connectingCont: CancellableContinuation<Unit>? = null
    private var writingCont: CancellableContinuation<Unit>? = null
    private var readingCont: CancellableContinuation<ByteArray>? = null
    private var subscribingCont: CancellableContinuation<Boolean>? = null
    private var pushCont: CancellableContinuation<ByteArray?>? = null
    private val pushes = ArrayDeque<ByteArray>()
    private var subscribed = false

    // Android allows one GATT operation at a time. An unanswered subscription blocks
    // the rest, so do not repeat it after reconnecting.
    private var subscriptionStalled = false
    private var connectionTimer: Job? = null
    private var operationTimer: Job? = null

    private val adapterReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context?, intent: Intent?) {
            if (intent?.action == BluetoothAdapter.ACTION_STATE_CHANGED) {
                refreshRadioState()
            }
        }
    }

    init {
        if (enableRadio && context != null) {
            val ctx = context
            runCatching {
                ctx.registerReceiver(adapterReceiver, IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED))
            }
            refreshRadioState()
        }
    }

    override val needsPermissions: Boolean
        get() {
            if (!enableRadio || context == null) return false
            return requiredPermissions().any { perm ->
                ContextCompat.checkSelfPermission(context, perm) != PackageManager.PERMISSION_GRANTED
            }
        }

    private fun hasScanPermission(): Boolean =
        context != null && requiredPermissions().all {
            ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED
        }

    override fun refreshRadioState() {
        if (!enableRadio) return
        val bt = adapter
        when {
            bt == null -> {
                _poweredOn.value = false
                _scanning.value = false
                _state.value = "Bluetooth is unavailable on this device."
                fail(ClockError.Disconnected)
            }
            !hasScanPermission() -> {
                _poweredOn.value = false
                _scanning.value = false
                _state.value = "Allow Nearby Devices permission in Settings to use Bluetooth."
            }
            !bt.isEnabled -> {
                _poweredOn.value = false
                _scanning.value = false
                _state.value = "Bluetooth is off. Turn it on in Settings."
                fail(ClockError.Disconnected)
            }
            else -> {
                _poweredOn.value = true
                if (!_connected.value) {
                    _state.value = "Bluetooth ready"
                }
            }
        }
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device ?: return
            val id = device.address ?: return
            val advName = result.scanRecord?.deviceName ?: runCatching { device.name }.getOrNull()
            recordDiscoveryMetadata(id, advName, result.rssi, device)
        }

        override fun onBatchScanResults(results: MutableList<ScanResult>) {
            results.forEach { onScanResult(ScanSettings.CALLBACK_TYPE_ALL_MATCHES, it) }
        }

        override fun onScanFailed(errorCode: Int) {
            scope.launch {
                _scanning.value = false
                _state.value = "Couldn’t scan for nearby clocks (code $errorCode)."
            }
        }
    }

    internal fun recordDiscoveryMetadata(
        id: String,
        advertisedName: String?,
        rssi: Int,
        device: BluetoothDevice? = null,
    ): Boolean {
        var changed = false
        if (device != null && !discoveredMap.containsKey(id)) {
            discoveredMap[id] = device
            changed = true
        }
        if (!advertisedName.isNullOrEmpty()) {
            val trimmed = advertisedName.take(64)
            if (advertisedNames[id] != trimmed) {
                advertisedNames[id] = trimmed
                changed = true
            }
        }
        if (rssi != 127) {
            val prev = rssiByDevice[id]
            if (prev == null || abs(prev - rssi) >= 4) {
                rssiByDevice[id] = rssi
                changed = true
            }
        }
        if (changed) {
            publishDiscoveredDevices()
        }
        return changed
    }

    private fun publishDiscoveredDevices() {
        val list = (discoveredMap.keys + advertisedNames.keys).distinct().map { id ->
            DiscoveredBleDevice(
                id = id,
                name = advertisedNames[id] ?: runCatching { discoveredMap[id]?.name }.getOrNull() ?: "SugarClock",
                rssi = rssiByDevice[id],
            )
        }.sortedWith(
            compareByDescending<DiscoveredBleDevice> { it.rssi ?: -120 }.thenBy { it.name }
        )
        _devices.value = list
    }

    override fun scan() {
        refreshRadioState()
        if (!enableRadio || !_poweredOn.value || !hasScanPermission()) {
            _scanning.value = false
            return
        }
        val scanner = adapter?.bluetoothLeScanner ?: return
        stopScan()
        discoveredMap.clear()
        advertisedNames.clear()
        rssiByDevice.clear()
        _devices.value = emptyList()
        _state.value = "Looking for nearby clocks"
        _scanning.value = true
        val filter = ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE_UUID)).build()
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()
        runCatching { scanner.startScan(listOf(filter), settings, scanCallback) }
            .onFailure {
                _scanning.value = false
                _state.value = "Bluetooth scan unavailable."
            }
    }

    override fun stopScan() {
        if (!_scanning.value) return
        _scanning.value = false
        if (hasScanPermission()) {
            runCatching { adapter?.bluetoothLeScanner?.stopScan(scanCallback) }
        }
    }

    override suspend fun connect(id: String) {
        refreshRadioState()
        if (!_poweredOn.value || context == null) throw ClockError.Unavailable(_state.value)
        if (preparing || connectingCont != null) throw ClockError.Busy
        preparing = true
        try {
            close()
            val device = PeripheralDiscovery.resolve(
                lookup = {
                    discoveredMap[id] ?: runCatching { adapter?.getRemoteDevice(id) }.getOrNull()
                },
                start = { scan() },
                stop = { stopScan() },
                available = { _poweredOn.value },
            )
            coroutineContext.ensureActive()
            stopScan()
            negotiatedMtu = 23
            lifecycle.begin(id)
            val generation = lifecycle.generation
            _state.value = "Connecting…"

            suspendCancellableCoroutine { cont ->
                connectingCont = cont
                startConnectionTimer(SessionPolicy.CONNECTION_TIMEOUT_MS, generation)
                val callback = createGattCallback(id, generation)
                gatt = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
                cont.invokeOnCancellation {
                    scope.launch {
                        if (lifecycle.generation == generation) close()
                    }
                }
            }
            coroutineContext.ensureActive()
        } finally {
            preparing = false
        }
    }

    private fun createGattCallback(deviceId: String, generation: Long) = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            scope.launch {
                if (lifecycle.generation != generation || gatt !== g) return@launch
                if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                    if (!lifecycle.didConnect(deviceId)) return@launch
                    stopScan()
                    startConnectionTimer(SessionPolicy.DISCOVERY_TIMEOUT_MS, generation)
                    // Request MTU 183 (180-byte protocol cap + 3-byte ATT overhead)
                    if (!g.requestMtu(183)) {
                        g.discoverServices()
                    }
                } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                    if (lifecycle.phase == ConnectionLifecycle.Phase.CONNECTING ||
                        lifecycle.phase == ConnectionLifecycle.Phase.DISCOVERING ||
                        lifecycle.acceptsDisconnect(deviceId)
                    ) {
                        _state.value = "Disconnected · Tap your clock to reconnect"
                        fail(ClockError.Disconnected)
                    }
                } else if (status != BluetoothGatt.GATT_SUCCESS) {
                    fail(ClockError.Disconnected)
                }
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            scope.launch {
                if (lifecycle.generation != generation || gatt !== g) return@launch
                if (status == BluetoothGatt.GATT_SUCCESS && mtu >= 23) {
                    negotiatedMtu = mtu
                }
                if (lifecycle.phase == ConnectionLifecycle.Phase.DISCOVERING) {
                    g.discoverServices()
                }
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            scope.launch {
                if (lifecycle.generation != generation || gatt !== g ||
                    lifecycle.phase != ConnectionLifecycle.Phase.DISCOVERING
                ) return@launch
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    fail(ClockError.Disconnected)
                    return@launch
                }
                val service = g.getService(SERVICE_UUID)
                if (service == null) {
                    fail(
                        ClockError.Unavailable(
                            "Unsupported firmware. Install Bluetooth-capable SugarClock firmware by USB or the existing Wi-Fi updater."
                        )
                    )
                    return@launch
                }
                val rx = service.getCharacteristic(REQUEST_UUID)
                val tx = service.getCharacteristic(RESPONSE_UUID)
                if (rx == null || tx == null) {
                    fail(ClockError.Malformed)
                    return@launch
                }
                requestChar = rx
                responseChar = tx
                if (!lifecycle.didDiscover(deviceId)) return@launch
                _connected.value = true
                _state.value = "Connected · Pairing may be requested on first access"
                connectionTimer?.cancel()
                val cont = connectingCont
                connectingCont = null
                cont?.resume(Unit)
            }
        }

        override fun onCharacteristicWrite(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            scope.launch {
                if (lifecycle.generation != generation || gatt !== g ||
                    lifecycle.phase != ConnectionLifecycle.Phase.READY ||
                    characteristic.uuid != REQUEST_UUID
                ) return@launch
                completeWrite(status, generation)
            }
        }

        @Deprecated("Deprecated in Java")
        @Suppress("OVERRIDE_DEPRECATION")
        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
                @Suppress("DEPRECATION")
                handleReadComplete(g, characteristic, characteristic.value, status, generation)
            }
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
            status: Int,
        ) {
            handleReadComplete(g, characteristic, value, status, generation)
        }

        override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            scope.launch {
                if (gatt !== g || descriptor.uuid != SUBSCRIPTION_UUID ||
                    descriptor.characteristic?.uuid != RESPONSE_UUID
                ) return@launch
                completeSubscription(status == BluetoothGatt.GATT_SUCCESS, generation)
            }
        }

        @Deprecated("Deprecated in Java")
        @Suppress("OVERRIDE_DEPRECATION")
        override fun onCharacteristicChanged(g: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
                // Take the value now: the next notification replaces it.
                @Suppress("DEPRECATION")
                handlePushed(g, characteristic, characteristic.value, generation)
            }
        }

        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
        ) {
            handlePushed(g, characteristic, value, generation)
        }
    }

    private fun handlePushed(
        g: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        value: ByteArray?,
        generation: Long,
    ) {
        scope.launch {
            if (gatt === g && characteristic.uuid == RESPONSE_UUID && value != null) receivePush(value, generation)
        }
    }

    // These boundaries hold no radio objects, so tests drive the same path.
    internal val sessionGeneration: Long get() = lifecycle.generation
    internal fun beginConnection(id: String) = lifecycle.begin(id)

    internal fun receivePush(value: ByteArray, generation: Long) {
        if (lifecycle.generation != generation || !subscribed) return
        val cont = pushCont
        if (cont != null) {
            operationTimer?.cancel()
            pushCont = null
            cont.resume(value)
        } else if (pushes.size < Frame.MAXIMUM) { // One reply never needs more pieces than bytes.
            pushes.addLast(value)
        }
    }

    internal fun completeSubscription(enabled: Boolean, generation: Long) {
        if (lifecycle.generation != generation) return
        val cont = subscribingCont ?: return
        operationTimer?.cancel()
        subscribingCont = null
        subscribed = enabled
        cont.resume(enabled)
    }

    private fun handleReadComplete(
        g: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        value: ByteArray?,
        status: Int,
        generation: Long,
    ) {
        scope.launch {
            if (lifecycle.generation != generation || gatt !== g ||
                lifecycle.phase != ConnectionLifecycle.Phase.READY ||
                characteristic.uuid != RESPONSE_UUID
            ) return@launch
            completeRead(value, status, generation)
        }
    }

    // The timer belongs to whichever operation is waiting; leave another one's running.
    internal fun completeWrite(status: Int, generation: Long) {
        if (lifecycle.generation != generation) return
        val cont = writingCont ?: return
        operationTimer?.cancel()
        writingCont = null
        if (status == BluetoothGatt.GATT_SUCCESS) {
            cont.resume(Unit)
        } else {
            cont.resumeWithException(gattStatusError(status))
        }
    }

    internal fun completeRead(value: ByteArray?, status: Int, generation: Long) {
        if (lifecycle.generation != generation) return
        val cont = readingCont ?: return
        operationTimer?.cancel()
        readingCont = null
        when {
            status != BluetoothGatt.GATT_SUCCESS -> cont.resumeWithException(gattStatusError(status))
            value != null -> cont.resume(value)
            else -> cont.resumeWithException(ClockError.Malformed)
        }
    }

    private fun gattStatusError(status: Int): ClockError = when (status) {
        BluetoothGatt.GATT_INSUFFICIENT_AUTHENTICATION,
        BluetoothGatt.GATT_INSUFFICIENT_ENCRYPTION ->
            ClockError.Unavailable("Pairing has changed or was rejected. Forget SugarClock in Bluetooth Settings, hold the clock’s middle button for 3 seconds, and pair again.")
        else -> ClockError.Disconnected
    }

    private fun startConnectionTimer(durationMs: Long, generation: Long) {
        connectionTimer?.cancel()
        connectionTimer = scope.launch {
            delay(durationMs)
            if (lifecycle.generation == generation) {
                fail(ClockError.Timeout)
                close()
            }
        }
    }

    private fun startOperationTimer(generation: Long) {
        startTimer(operationTimeoutMs, generation) {
            fail(ClockError.Timeout)
            close()
        }
    }

    private fun startTimer(durationMs: Long, generation: Long, expired: () -> Unit) {
        operationTimer?.cancel()
        operationTimer = scope.launch {
            delay(durationMs)
            if (lifecycle.generation == generation) expired()
        }
    }

    override suspend fun write(packet: ByteArray) {
        val g = gatt ?: throw ClockError.Disconnected
        val rx = requestChar ?: throw ClockError.Disconnected
        if (!_connected.value) throw ClockError.Disconnected
        if (writingCont != null || readingCont != null) throw ClockError.Busy
        coroutineContext.ensureActive()
        val generation = lifecycle.generation
        suspendCancellableCoroutine { cont ->
            writingCont = cont
            startOperationTimer(generation)
            val started = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                g.writeCharacteristic(rx, packet, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) ==
                    BluetoothStatusCodes.SUCCESS
            } else {
                @Suppress("DEPRECATION")
                rx.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                @Suppress("DEPRECATION")
                rx.value = packet
                @Suppress("DEPRECATION")
                g.writeCharacteristic(rx)
            }
            if (!started) {
                operationTimer?.cancel()
                writingCont = null
                cont.resumeWithException(ClockError.Disconnected)
            }
            cont.invokeOnCancellation {
                scope.launch { if (lifecycle.generation == generation) close() }
            }
        }
        coroutineContext.ensureActive()
    }

    override suspend fun read(): ByteArray {
        val g = gatt ?: throw ClockError.Disconnected
        val tx = responseChar ?: throw ClockError.Disconnected
        if (!_connected.value) throw ClockError.Disconnected
        if (writingCont != null || readingCont != null) throw ClockError.Busy
        coroutineContext.ensureActive()
        val generation = lifecycle.generation
        val data = suspendCancellableCoroutine { cont ->
            readingCont = cont
            startOperationTimer(generation)
            if (!g.readCharacteristic(tx)) {
                operationTimer?.cancel()
                readingCont = null
                cont.resumeWithException(ClockError.Disconnected)
            }
            cont.invokeOnCancellation {
                scope.launch { if (lifecycle.generation == generation) close() }
            }
        }
        coroutineContext.ensureActive()
        return data
    }

    override suspend fun subscribe(): Boolean {
        val g = gatt ?: throw ClockError.Disconnected
        val tx = responseChar ?: throw ClockError.Disconnected
        if (!_connected.value) throw ClockError.Disconnected
        if (tx.properties and BluetoothGattCharacteristic.PROPERTY_NOTIFY == 0) return false
        val descriptor = tx.getDescriptor(SUBSCRIPTION_UUID) ?: return false
        return awaitSubscription {
            val enable = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
            g.setCharacteristicNotification(tx, true) &&
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    g.writeDescriptor(descriptor, enable) == BluetoothStatusCodes.SUCCESS
                } else {
                    @Suppress("DEPRECATION")
                    descriptor.value = enable
                    @Suppress("DEPRECATION")
                    g.writeDescriptor(descriptor)
                }
        }
    }

    internal suspend fun awaitSubscription(start: () -> Boolean): Boolean {
        if (writingCont != null || readingCont != null || subscribingCont != null) throw ClockError.Busy
        if (subscriptionStalled) return false
        coroutineContext.ensureActive()
        val generation = lifecycle.generation
        val enabled = suspendCancellableCoroutine { cont ->
            subscribingCont = cont
            startTimer(SessionPolicy.SUBSCRIPTION_TIMEOUT_MS, generation) {
                subscriptionStalled = true
                completeSubscription(false, generation)
            }
            if (!start()) completeSubscription(false, generation)
            cont.invokeOnCancellation {
                scope.launch { if (lifecycle.generation == generation) close() }
            }
        }
        coroutineContext.ensureActive()
        return enabled
    }

    override fun discardPushed() = pushes.clear()

    override suspend fun pushed(timeoutMs: Long): ByteArray? {
        if (writingCont != null || readingCont != null || pushCont != null) throw ClockError.Busy
        coroutineContext.ensureActive()
        pushes.removeFirstOrNull()?.let { return it }
        if (!subscribed) throw ClockError.Disconnected
        val generation = lifecycle.generation
        val data = suspendCancellableCoroutine { cont ->
            pushCont = cont
            startTimer(timeoutMs, generation) {
                pushCont = null
                cont.resume(null)
            }
            cont.invokeOnCancellation {
                scope.launch { if (lifecycle.generation == generation) close() }
            }
        }
        coroutineContext.ensureActive()
        return data
    }

    private fun fail(error: Throwable) {
        _connected.value = false
        operationTimer?.cancel()
        connectionTimer?.cancel()
        val c1 = connectingCont; connectingCont = null
        val c2 = writingCont; writingCont = null
        val c3 = readingCont; readingCont = null
        val c4 = subscribingCont; subscribingCont = null
        val c5 = pushCont; pushCont = null
        subscribed = false
        pushes.clear()
        c1?.resumeWithException(error)
        c2?.resumeWithException(error)
        c3?.resumeWithException(error)
        c4?.resumeWithException(error)
        c5?.resumeWithException(error)
    }

    override fun close() {
        stopScan()
        lifecycle.reset()
        fail(ClockError.Disconnected)
        val g = gatt
        gatt = null
        requestChar = null
        responseChar = null
        if (g != null && hasScanPermission()) {
            runCatching { g.disconnect() }
            runCatching { g.close() }
        }
    }

    fun release() {
        close()
        val ctx = context
        if (enableRadio && ctx != null) {
            runCatching { ctx.unregisterReceiver(adapterReceiver) }
        }
    }
}
