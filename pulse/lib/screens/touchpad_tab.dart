import 'dart:async';

import 'package:flutter/material.dart';
import 'package:sensors_plus/sensors_plus.dart';

import '../protocol/khaos_connection.dart';
import '../protocol/udp_codec.dart';

class TouchpadTab extends StatefulWidget {
  const TouchpadTab({super.key, required this.connection});

  final KhaosConnection connection;

  @override
  State<TouchpadTab> createState() => _TouchpadTabState();
}

class _TouchpadTabState extends State<TouchpadTab> {
  final Map<int, Offset> _pointers = {};
  final TextEditingController _textCtrl = TextEditingController();

  DateTime? _touchStart;
  int _maxPointersInGesture = 0;
  double _totalMoveDistance = 0.0;
  DateTime? _lastTapTime;

  double _accX = 0.0;
  double _accY = 0.0;
  double _scrollAccX = 0.0;
  double _scrollAccY = 0.0;

  bool _dragLocked = false;
  bool _airMouseToggle = false;
  bool _airMouseHold = false;
  double _airAccX = 0.0;
  double _airAccY = 0.0;
  StreamSubscription<GyroscopeEvent>? _gyroSub;

  @override
  void initState() {
    super.initState();
    _gyroSub = gyroscopeEventStream(
      samplingPeriod: SensorInterval.gameInterval,
    ).listen(_onGyroEvent, onError: (_) {});
  }

  void _onGyroEvent(GyroscopeEvent event) {
    if (!(_airMouseToggle || _airMouseHold) || !widget.connection.isConnected) {
      return;
    }
    const deadzone = 0.06;
    final gx = event.z.abs() < deadzone ? 0.0 : -event.z;
    final gy = event.x.abs() < deadzone ? 0.0 : -event.x;
    if (gx == 0.0 && gy == 0.0) return;

    final sens = widget.connection.config.airMouseSensitivity;
    _airAccX += gx * sens;
    _airAccY += gy * sens;

    final dx = _airAccX.truncate();
    final dy = _airAccY.truncate();
    if (dx != 0 || dy != 0) {
      _airAccX -= dx;
      _airAccY -= dy;
      widget.connection.sendMove(dx, dy);
    }
  }

  void _onPointerDown(PointerDownEvent event) {
    if (_pointers.isEmpty) {
      _touchStart = DateTime.now();
      _maxPointersInGesture = 1;
      _totalMoveDistance = 0.0;
      _accX = 0.0;
      _accY = 0.0;
      _scrollAccX = 0.0;
      _scrollAccY = 0.0;
    }
    _pointers[event.pointer] = event.localPosition;
    if (_pointers.length > _maxPointersInGesture) {
      _maxPointersInGesture = _pointers.length;
    }
  }

  void _onPointerMove(PointerMoveEvent event) {
    final prev = _pointers[event.pointer];
    _pointers[event.pointer] = event.localPosition;
    if (prev == null || !widget.connection.isConnected) return;

    final delta = event.localPosition - prev;
    _totalMoveDistance += delta.distance;

    if (_pointers.length == 1) {
      final sens = widget.connection.config.touchSensitivity;
      _accX += delta.dx * sens;
      _accY += delta.dy * sens;
      final dx = _accX.truncate();
      final dy = _accY.truncate();
      if (dx != 0 || dy != 0) {
        _accX -= dx;
        _accY -= dy;
        widget.connection.sendMove(dx, dy);
      }
    } else if (_pointers.length == 2) {
      _scrollAccX += delta.dx / 24.0;
      _scrollAccY += delta.dy / 24.0;
      final sx = _scrollAccX.truncate();
      final sy = _scrollAccY.truncate();
      if (sx != 0 || sy != 0) {
        _scrollAccX -= sx;
        _scrollAccY -= sy;
        widget.connection.sendScroll(sx, sy);
      }
    }
  }

  void _onPointerUpOrCancel(PointerEvent event) {
    _pointers.remove(event.pointer);
    if (_pointers.isEmpty && _touchStart != null) {
      final elapsed = DateTime.now().difference(_touchStart!).inMilliseconds;
      if (elapsed < 230 && _totalMoveDistance < 12.0 && widget.connection.isConnected) {
        if (_maxPointersInGesture == 1) {
          final now = DateTime.now();
          if (_lastTapTime != null && now.difference(_lastTapTime!).inMilliseconds < 280) {
            widget.connection.sendButton(UdpCodec.buttonLeft, UdpCodec.stateDouble);
            _lastTapTime = null;
          } else {
            widget.connection.sendButton(UdpCodec.buttonLeft, UdpCodec.stateClick);
            _lastTapTime = now;
          }
        } else if (_maxPointersInGesture == 2) {
          widget.connection.sendButton(UdpCodec.buttonRight, UdpCodec.stateClick);
        }
      }
      _touchStart = null;
    }
  }

  void _toggleDragLock() {
    if (!widget.connection.isConnected) return;
    setState(() => _dragLocked = !_dragLocked);
    widget.connection.sendButton(
      UdpCodec.buttonLeft,
      _dragLocked ? UdpCodec.stateDown : UdpCodec.stateUp,
    );
  }

  Future<void> _sendTypedText() async {
    final text = _textCtrl.text;
    if (text.isEmpty || !widget.connection.isConnected) return;
    await widget.connection.callAction('keyboard.type_text', {'text': text});
    _textCtrl.clear();
  }

  @override
  void dispose() {
    _gyroSub?.cancel();
    _textCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final connected = widget.connection.isConnected;
    final airActive = _airMouseToggle || _airMouseHold;

    return Padding(
      padding: const EdgeInsets.all(14),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: FilledButton.tonalIcon(
                  onPressed: () => setState(() => _airMouseToggle = !_airMouseToggle),
                  icon: Icon(airActive ? Icons.screen_rotation : Icons.phonelink_setup),
                  label: Text(_airMouseToggle ? 'Air-Mouse: AÇIK' : 'Air-Mouse: Kapalı'),
                  style: FilledButton.styleFrom(
                    backgroundColor: airActive
                        ? Theme.of(context).colorScheme.primary.withValues(alpha: 0.25)
                        : null,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Listener(
                onPointerDown: (_) => setState(() => _airMouseHold = true),
                onPointerUp: (_) => setState(() => _airMouseHold = false),
                onPointerCancel: (_) => setState(() => _airMouseHold = false),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  decoration: BoxDecoration(
                    color: _airMouseHold
                        ? Theme.of(context).colorScheme.primary
                        : const Color(0xFF1F2937),
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Text(
                    'Basılı Tut Air',
                    style: TextStyle(
                      fontWeight: FontWeight.w600,
                      color: _airMouseHold ? Colors.black : Colors.white,
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Expanded(
            child: Listener(
              behavior: HitTestBehavior.opaque,
              onPointerDown: _onPointerDown,
              onPointerMove: _onPointerMove,
              onPointerUp: _onPointerUpOrCancel,
              onPointerCancel: _onPointerUpOrCancel,
              child: Container(
                width: double.infinity,
                decoration: BoxDecoration(
                  color: const Color(0xFF121822),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(
                    color: connected
                        ? Theme.of(context).colorScheme.primary.withValues(alpha: 0.45)
                        : const Color(0xFF262C36),
                    width: 1.5,
                  ),
                ),
                child: Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.touch_app,
                        size: 44,
                        color: Colors.white.withValues(alpha: 0.18),
                      ),
                      const SizedBox(height: 8),
                      Text(
                        '1 Parmak: İmleç / Tık  •  2 Parmak: Kaydır / Sağ Tık',
                        style: TextStyle(
                          fontSize: 12,
                          color: Colors.white.withValues(alpha: 0.45),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: connected
                      ? () => widget.connection.sendButton(UdpCodec.buttonLeft, UdpCodec.stateClick)
                      : null,
                  child: const Text('Sol Tık'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton.tonal(
                  onPressed: connected ? _toggleDragLock : null,
                  child: Text(_dragLocked ? 'Sürükle: KİLİTLİ' : 'Sürükle Kilidi'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: OutlinedButton(
                  onPressed: connected
                      ? () => widget.connection.sendButton(UdpCodec.buttonRight, UdpCodec.stateClick)
                      : null,
                  child: const Text('Sağ Tık'),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _textCtrl,
                  decoration: const InputDecoration(
                    hintText: 'PC klavyesine metin yaz...',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                  onSubmitted: (_) => _sendTypedText(),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filledTonal(
                tooltip: 'Metni Yaz',
                onPressed: connected ? _sendTypedText : null,
                icon: const Icon(Icons.send),
              ),
              IconButton.outlined(
                tooltip: 'Enter',
                onPressed: connected
                    ? () => widget.connection.callAction('keyboard.press', {'key': 'enter'})
                    : null,
                icon: const Icon(Icons.keyboard_return),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
