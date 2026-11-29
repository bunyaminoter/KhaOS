import 'package:flutter/services.dart';

typedef WatchCommandHandler = Future<void> Function(
  String action,
  Map<String, dynamic> params,
);

class NativeBridge {
  static const MethodChannel _channel = MethodChannel('com.khaos.pulse/bridge');

  static void setWatchCommandHandler(WatchCommandHandler handler) {
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'onWatchCommand') {
        final args = Map<String, dynamic>.from(call.arguments as Map? ?? {});
        final action = args['action']?.toString() ?? '';
        final rawParams = args['params'] as Map? ?? {};
        final params = Map<String, dynamic>.from(rawParams);
        if (action.isNotEmpty) {
          await handler(action, params);
        }
      }
    });
  }

  static Future<bool> startMediaBridge() async {
    try {
      final res = await _channel.invokeMethod<bool>('startMediaBridge');
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> stopMediaBridge() async {
    try {
      final res = await _channel.invokeMethod<bool>('stopMediaBridge');
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<void> updateMediaMetadata({
    required String title,
    required String artist,
    required bool isPlaying,
    required int volume,
  }) async {
    try {
      await _channel.invokeMethod('updateMediaMetadata', {
        'title': title,
        'artist': artist,
        'isPlaying': isPlaying,
        'volume': volume,
      });
    } on MissingPluginException {
      return;
    }
  }

  static Future<bool> isMediaBridgeRunning() async {
    try {
      final res = await _channel.invokeMethod<bool>('isMediaBridgeRunning');
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<String?> startVoiceRecognition() async {
    try {
      return await _channel.invokeMethod<String>('startVoiceRecognition');
    } on MissingPluginException {
      return null;
    }
  }

  static Future<Map<String, String>> readPhoneContacts() async {
    try {
      final raw = await _channel.invokeMapMethod<dynamic, dynamic>('readPhoneContacts');
      if (raw == null) return {};
      return raw.map((k, v) => MapEntry(k.toString(), v.toString()));
    } on MissingPluginException {
      return {};
    }
  }

  static Future<Map<String, dynamic>> getBluetoothWatchInfo() async {
    try {
      final raw = await _channel.invokeMapMethod<dynamic, dynamic>('getBluetoothWatchInfo');
      if (raw == null) return {'connected': false, 'name': ''};
      return Map<String, dynamic>.from(raw);
    } on MissingPluginException {
      return {'connected': false, 'name': ''};
    }
  }

  static Future<Map<String, dynamic>?> recordWatchAudio({
    bool keepScoOpen = false,
    bool isConfirmation = false,
  }) async {
    try {
      final raw = await _channel.invokeMapMethod<dynamic, dynamic>('recordWatchAudio', {
        'keepScoOpen': keepScoOpen,
        'isConfirmation': isConfirmation,
      });
      if (raw == null) return null;
      return Map<String, dynamic>.from(raw);
    } on MissingPluginException {
      return null;
    }
  }

  static Future<bool> speakOnWatch(
    String text, {
    bool keepScoOpen = false,
    bool playReadyBeep = false,
  }) async {
    try {
      final res = await _channel.invokeMethod<bool>('speakOnWatch', {
        'text': text,
        'keepScoOpen': keepScoOpen,
        'playReadyBeep': playReadyBeep,
      });
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> endWatchAudioSession() async {
    try {
      final res = await _channel.invokeMethod<bool>('endWatchAudioSession');
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  static Future<bool> openBluetoothSettings() async {
    try {
      final res = await _channel.invokeMethod<bool>('openBluetoothSettings');
      return res ?? false;
    } on MissingPluginException {
      return false;
    }
  }
}
