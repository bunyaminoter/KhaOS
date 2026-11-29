import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import '../models/connection_config.dart';
import '../models/pc_status.dart';
import '../services/native_bridge.dart';
import 'udp_codec.dart';

enum ConnectionStateKind { disconnected, connecting, connected }

class KhaosConnection extends ChangeNotifier {
  KhaosConnection() {
    NativeBridge.setWatchCommandHandler(_handleWatchCommand);
  }

  ConnectionConfig _config = const ConnectionConfig();
  ConnectionStateKind _state = ConnectionStateKind.disconnected;
  PcStatus _status = const PcStatus();
  String? _lastError;
  bool _watchBridgeEnabled = false;
  bool _watchVoiceBusy = false;
  String? _lastWatchTranscript;
  String? _lastWatchReply;

  WebSocket? _ws;
  StreamSubscription<dynamic>? _wsSub;
  RawDatagramSocket? _udpSocket;
  InternetAddress? _udpTargetAddr;
  int _udpPort = 8766;
  UdpCodec? _udpCodec;
  Timer? _pingTimer;
  int _reqCounter = 0;
  final Map<String, Completer<Map<String, dynamic>>> _pending = {};

  ConnectionConfig get config => _config;
  ConnectionStateKind get state => _state;
  PcStatus get status => _status;
  String? get lastError => _lastError;
  bool get isConnected => _state == ConnectionStateKind.connected;
  bool get watchBridgeEnabled => _watchBridgeEnabled;
  bool get watchVoiceBusy => _watchVoiceBusy;
  String? get lastWatchTranscript => _lastWatchTranscript;
  String? get lastWatchReply => _lastWatchReply;

  void updateLocalConfig(ConnectionConfig cfg) {
    _config = cfg;
    notifyListeners();
  }

  Future<void> _handleWatchCommand(String action, Map<String, dynamic> params) async {
    if (action == 'watch.voice_trigger') {
      unawaited(triggerWatchVoiceCommand());
      return;
    }
    if (!isConnected) return;
    try {
      await callAction(action, params);
      await Future<void>.delayed(const Duration(milliseconds: 350));
      await refreshStatus();
    } catch (_) {}
  }

  Future<void> connect(ConnectionConfig cfg) async {
    await disconnect();
    _config = cfg;
    _lastError = null;
    _state = ConnectionStateKind.connecting;
    notifyListeners();

    try {
      if (cfg.host.trim().isEmpty) {
        throw const SocketException('PC IP adresi boş olamaz.');
      }
      if (cfg.token.trim().isEmpty) {
        throw StateError('Auth token boş olamaz. Ayarlardan Core tokenını girin.');
      }

      final uri = 'ws://${cfg.host.trim()}:${cfg.wsPort}/ws';
      final ws = await WebSocket.connect(uri).timeout(const Duration(seconds: 6));
      _ws = ws;

      final welcomeCompleter = Completer<Map<String, dynamic>>();
      _wsSub = ws.listen(
        (raw) {
          if (raw is! String) return;
          final msg = jsonDecode(raw) as Map<String, dynamic>;
          if (!welcomeCompleter.isCompleted) {
            welcomeCompleter.complete(msg);
            return;
          }
          _onWsMessage(msg);
        },
        onError: (Object err) {
          if (!welcomeCompleter.isCompleted) {
            welcomeCompleter.completeError(err);
          } else {
            _handleDisconnect('WebSocket hatası: $err');
          }
        },
        onDone: () {
          if (!welcomeCompleter.isCompleted) {
            welcomeCompleter.completeError(
              const WebSocketException('Sunucu bağlantıyı kapattı.'),
            );
          } else {
            _handleDisconnect('Bağlantı kapandı.');
          }
        },
      );

      ws.add(jsonEncode({
        'type': 'hello',
        'token': cfg.token.trim(),
        'client': 'pulse-android',
        'version': '0.1.0',
      }));

      final welcome = await welcomeCompleter.future.timeout(const Duration(seconds: 6));
      if (welcome['type'] == 'error') {
        throw StateError(welcome['message']?.toString() ?? 'Kimlik doğrulama reddedildi.');
      }
      if (welcome['type'] != 'welcome') {
        throw StateError('Beklenmeyen el sıkışma yanıtı: ${welcome['type']}');
      }

      final sessionHex = welcome['session']?.toString() ?? '';
      _udpPort = (welcome['udp_port'] as num?)?.toInt() ?? 8766;
      _udpCodec = UdpCodec(sessionHex);

      final parsedAddr = InternetAddress.tryParse(cfg.host.trim());
      if (parsedAddr != null) {
        _udpTargetAddr = parsedAddr;
      } else {
        final resolved = await InternetAddress.lookup(cfg.host.trim());
        _udpTargetAddr = resolved.first;
      }
      _udpSocket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);

      _pingTimer = Timer.periodic(const Duration(seconds: 15), (_) {
        try {
          _ws?.add(jsonEncode({'type': 'ping'}));
        } catch (_) {}
      });

      _state = ConnectionStateKind.connected;
      notifyListeners();
      unawaited(refreshStatus());
    } catch (err) {
      await _cleanupSockets();
      _state = ConnectionStateKind.disconnected;
      _lastError = _friendlyError(err);
      notifyListeners();
    }
  }

  String _friendlyError(Object err) {
    final msg = err.toString();
    if (msg.contains('SocketException') || msg.contains('TimeoutException')) {
      return 'PC ($configHostSummary) erişilemiyor. Core açık ve güvenlik duvarı izinli mi?';
    }
    return msg;
  }

  String get configHostSummary => '${_config.host}:${_config.wsPort}';

  void _onWsMessage(Map<String, dynamic> msg) {
    final type = msg['type']?.toString();
    if (type == 'result') {
      final id = msg['id']?.toString();
      if (id != null) {
        final completer = _pending.remove(id);
        if (completer != null && !completer.isCompleted) {
          completer.complete(msg);
        }
      }
    }
  }

  void _handleDisconnect(String reason) {
    _lastError = reason;
    unawaited(_cleanupSockets());
    _state = ConnectionStateKind.disconnected;
    notifyListeners();
  }

  Future<void> disconnect() async {
    _lastError = null;
    await _cleanupSockets();
    if (_state != ConnectionStateKind.disconnected) {
      _state = ConnectionStateKind.disconnected;
      notifyListeners();
    }
  }

  Future<void> _cleanupSockets() async {
    _pingTimer?.cancel();
    _pingTimer = null;

    for (final c in _pending.values) {
      if (!c.isCompleted) {
        c.completeError(StateError('Bağlantı kapatıldı.'));
      }
    }
    _pending.clear();

    await _wsSub?.cancel();
    _wsSub = null;
    try {
      await _ws?.close();
    } catch (_) {}
    _ws = null;

    _udpSocket?.close();
    _udpSocket = null;
    _udpTargetAddr = null;
    _udpCodec = null;
  }

  Future<Map<String, dynamic>> callAction(
    String name, [
    Map<String, dynamic> params = const {},
    Duration timeout = const Duration(seconds: 8),
  ]) async {
    final ws = _ws;
    if (ws == null || !isConnected) {
      throw StateError('KhaOS Core bağlantısı yok.');
    }

    final id = 'pulse-${++_reqCounter}';
    final completer = Completer<Map<String, dynamic>>();
    _pending[id] = completer;

    ws.add(jsonEncode({
      'type': 'action',
      'id': id,
      'name': name,
      'params': params,
    }));

    return completer.future.timeout(
      timeout,
      onTimeout: () {
        _pending.remove(id);
        throw TimeoutException('Aksiyon zaman aşımına uğradı: $name');
      },
    );
  }

  Future<Map<String, dynamic>> syncContacts(
    Map<String, String> contacts, {
    bool replace = false,
  }) {
    return callAction(
      'whatsapp.contacts_sync',
      {'contacts': contacts, 'replace': replace},
      const Duration(seconds: 15),
    );
  }

  void sendMove(int dx, int dy) {
    if (!isConnected || (dx == 0 && dy == 0)) return;
    final sock = _udpSocket;
    final addr = _udpTargetAddr;
    final codec = _udpCodec;
    if (sock == null || addr == null || codec == null) return;
    sock.send(codec.encodeMove(dx, dy), addr, _udpPort);
  }

  void sendScroll(int dx, int dy) {
    if (!isConnected || (dx == 0 && dy == 0)) return;
    final sock = _udpSocket;
    final addr = _udpTargetAddr;
    final codec = _udpCodec;
    if (sock == null || addr == null || codec == null) return;
    sock.send(codec.encodeScroll(dx, dy), addr, _udpPort);
  }

  void sendButton(int button, int state) {
    if (!isConnected) return;
    final sock = _udpSocket;
    final addr = _udpTargetAddr;
    final codec = _udpCodec;
    if (sock == null || addr == null || codec == null) return;
    sock.send(codec.encodeButton(button, state), addr, _udpPort);
  }

  Map<String, dynamic>? _tryDecodeJsonMap(String body) {
    try {
      final parsed = jsonDecode(body);
      return parsed is Map<String, dynamic> ? parsed : null;
    } on FormatException {
      return null;
    }
  }

  Future<String> askBrain(String text) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 6);
    try {
      final uri = Uri.parse(
        'http://${_config.host.trim()}:${_config.brainPort}/ask',
      );
      final req = await client.postUrl(uri);
      req.headers.set('Content-Type', 'application/json; charset=utf-8');
      req.headers.set('X-KhaOS-Token', _config.token.trim());
      req.add(utf8.encode(jsonEncode({'text': text})));

      final resp = await req.close().timeout(const Duration(seconds: 120));
      final body = await resp.transform(utf8.decoder).join();
      final decoded = _tryDecodeJsonMap(body);

      if (resp.statusCode == 401) {
        return 'Yetkilendirme hatası: Core tokenını kontrol edin.';
      }
      if (resp.statusCode >= 400) {
        return decoded?['error']?.toString() ??
            'Brain HTTP ${resp.statusCode}: ${body.trim()}';
      }
      return decoded?['reply']?.toString() ?? 'Tamam.';
    } on SocketException {
      return "KhaOS Brain'e ulaşılamadı (${_config.brainPort} portu veya KHAOS açık mı?).";
    } on TimeoutException {
      return 'KhaOS Brain yanıt süresi doldu.';
    } catch (err) {
      return 'Hata: $err';
    } finally {
      client.close(force: true);
    }
  }

  Future<Map<String, String>> askBrainAudio(
    Uint8List wavBytes, {
    int sampleRate = 16000,
    String source = 'watch',
    bool speakOnPc = true,
  }) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 6);
    try {
      final uri = Uri.parse(
        'http://${_config.host.trim()}:${_config.brainPort}/ask_audio'
        '?source=$source&speak=${speakOnPc ? 1 : 0}&sample_rate=$sampleRate',
      );
      final req = await client.postUrl(uri);
      req.headers.set('Content-Type', 'audio/wav');
      req.headers.set('X-KhaOS-Token', _config.token.trim());
      req.add(wavBytes);

      final resp = await req.close().timeout(const Duration(seconds: 120));
      final body = await resp.transform(utf8.decoder).join();
      final decoded = _tryDecodeJsonMap(body);

      if (resp.statusCode == 401) {
        return {
          'transcript': '',
          'reply': 'Yetkilendirme hatası: Core tokenını kontrol edin.',
        };
      }
      if (resp.statusCode == 404) {
        return {
          'transcript': '',
          'reply':
              "PC'deki KhaOS Brain henüz yenilenmemiş (/ask_audio yok). PC'de Kontrol Merkezinden 'Yeniden Başlat'a basın.",
        };
      }
      if (resp.statusCode >= 400 || decoded?['ok'] == false) {
        return {
          'transcript': '',
          'reply': decoded?['error']?.toString() ??
              'Brain HTTP ${resp.statusCode}: ${body.trim()}',
        };
      }
      return {
        'transcript': decoded?['transcript']?.toString() ?? '',
        'reply': decoded?['reply']?.toString() ?? 'Tamam.',
        'needsConfirmation': (decoded?['needs_confirmation'] == true).toString(),
      };
    } on SocketException {
      return {
        'transcript': '',
        'reply': "KhaOS Brain'e ulaşılamadı (${_config.brainPort} portu veya KHAOS açık mı?).",
      };
    } on TimeoutException {
      return {'transcript': '', 'reply': 'KhaOS Brain yanıt süresi doldu.'};
    } catch (err) {
      return {'transcript': '', 'reply': 'Hata: $err'};
    } finally {
      client.close(force: true);
    }
  }

  Future<Map<String, String>> _captureAndAskOnce({
    String sourceFallback = 'phone_sco',
    bool keepScoOpen = false,
    bool isConfirmation = false,
  }) async {
    final capture = await NativeBridge.recordWatchAudio(
      keepScoOpen: keepScoOpen,
      isConfirmation: isConfirmation,
    );
    if (capture == null || capture['wav'] is! Uint8List) {
      return {
        'transcript': '',
        'reply': 'Saat mikrofonu başlatılamadı.',
        'usedWatchMic': 'false',
        'watchWillSpeak': 'false',
      };
    }

    final wav = capture['wav'] as Uint8List;
    final sr = (capture['sampleRate'] as num?)?.toInt() ?? 16000;
    final usedWatchMic = capture['usedWatchMic'] == true;
    final ttsReady = capture['ttsReady'] == true;
    final watchWillSpeak = usedWatchMic && ttsReady;
    final gotSpeech = capture['gotSpeech'] == true;
    final peakRms = (capture['peakRms'] as num?)?.toInt() ?? 0;
    final devName = capture['deviceName']?.toString() ?? '';

    if ((!gotSpeech && peakRms < 35) || wav.lengthInBytes <= 1024) {
      return {
        'transcript': '',
        'reply': 'Ses algılanamadı, tekrar deneyin.',
        'usedWatchMic': usedWatchMic.toString(),
        'watchWillSpeak': 'false',
        'deviceName': devName,
      };
    }

    if (_watchBridgeEnabled) {
      await NativeBridge.updateMediaMetadata(
        title: '🧠 Düşünüyor...',
        artist: 'KhaOS Brain',
        isPlaying: _status.isPlaying,
        volume: _status.volumeLevel,
      );
    }

    final res = await askBrainAudio(
      wav,
      sampleRate: sr,
      source: usedWatchMic ? 'watch' : sourceFallback,
      speakOnPc: !watchWillSpeak,
    );
    return {
      'transcript': res['transcript'] ?? '',
      'reply': res['reply'] ?? 'Tamam.',
      'needsConfirmation': res['needsConfirmation'] ?? 'false',
      'usedWatchMic': usedWatchMic.toString(),
      'watchWillSpeak': watchWillSpeak.toString(),
      'deviceName': devName,
    };
  }

  Future<Map<String, String>> triggerWatchVoiceCommand({bool allowAutoConfirm = true}) async {
    if (_watchVoiceBusy) {
      return {'transcript': '', 'reply': 'Saat sesli komutu zaten sürüyor.', 'usedWatchMic': 'false'};
    }
    _watchVoiceBusy = true;
    notifyListeners();

    try {
      final first = await _captureAndAskOnce(keepScoOpen: true);
      final transcript = first['transcript'] ?? '';
      var finalReply = first['reply'] ?? 'Tamam.';
      final watchWillSpeak = first['watchWillSpeak'] == 'true';
      var confirmTranscript = '';
      var confirmReply = '';

      if (first['needsConfirmation'] == 'true' && allowAutoConfirm) {
        if (_watchBridgeEnabled) {
          await NativeBridge.updateMediaMetadata(
            title: '❓ Onaylıyor musun?',
            artist: 'Evet veya Hayır deyin',
            isPlaying: _status.isPlaying,
            volume: _status.volumeLevel,
          );
        }
        if (watchWillSpeak && finalReply.isNotEmpty) {
          await NativeBridge.speakOnWatch(
            finalReply,
            keepScoOpen: true,
            playReadyBeep: true,
          );
        } else {
          await Future<void>.delayed(const Duration(milliseconds: 250));
        }
        final second = await _captureAndAskOnce(
          keepScoOpen: watchWillSpeak,
          isConfirmation: true,
        );
        confirmTranscript = second['transcript'] ?? '';
        confirmReply = second['reply'] ?? '';
        if (confirmReply.isNotEmpty) {
          finalReply = confirmReply;
        }
        if (watchWillSpeak && finalReply.isNotEmpty) {
          await NativeBridge.speakOnWatch(
            finalReply,
            keepScoOpen: false,
            playReadyBeep: false,
          );
        }
      } else if (watchWillSpeak && finalReply.isNotEmpty) {
        await NativeBridge.speakOnWatch(
          finalReply,
          keepScoOpen: false,
          playReadyBeep: false,
        );
      }

      _lastWatchTranscript = confirmTranscript.isNotEmpty ? confirmTranscript : transcript;
      _lastWatchReply = finalReply;

      if (_watchBridgeEnabled) {
        await NativeBridge.updateMediaMetadata(
          title: '🤖 $finalReply',
          artist: _lastWatchTranscript!.isNotEmpty ? '⌚ $_lastWatchTranscript' : 'KhaOS Brain',
          isPlaying: _status.isPlaying,
          volume: _status.volumeLevel,
        );
        unawaited(
          Future<void>.delayed(const Duration(seconds: 5), () async {
            await refreshStatus();
          }),
        );
      } else {
        unawaited(refreshStatus());
      }

      return {
        'transcript': transcript,
        'reply': first['reply'] ?? finalReply,
        'confirmTranscript': confirmTranscript,
        'confirmReply': confirmReply,
        'finalReply': finalReply,
        'usedWatchMic': first['usedWatchMic'] ?? 'false',
        'deviceName': first['deviceName'] ?? '',
      };
    } finally {
      await NativeBridge.endWatchAudioSession();
      _watchVoiceBusy = false;
      notifyListeners();
    }
  }

  Future<void> toggleWatchBridge(bool enable) async {
    if (enable) {
      final ok = await NativeBridge.startMediaBridge();
      _watchBridgeEnabled = ok;
      if (ok && isConnected) {
        await _syncWatchMetadata();
      }
    } else {
      await NativeBridge.stopMediaBridge();
      _watchBridgeEnabled = false;
    }
    notifyListeners();
  }

  Future<void> _syncWatchMetadata() async {
    if (!_watchBridgeEnabled) return;
    await NativeBridge.updateMediaMetadata(
      title: _status.trackTitle,
      artist: _status.trackArtist,
      isPlaying: _status.isPlaying,
      volume: _status.volumeLevel,
    );
  }

  Future<void> refreshStatus() async {
    if (!isConnected) return;
    var next = _status;

    try {
      final results = await Future.wait([
        callAction('volume.get').catchError((_) => <String, dynamic>{}),
        callAction('media.now_playing').catchError((_) => <String, dynamic>{}),
        callAction('system.stats').catchError((_) => <String, dynamic>{}),
        callAction('system.brightness_get').catchError((_) => <String, dynamic>{}),
        callAction('apps.list').catchError((_) => <String, dynamic>{}),
      ]);

      final volRes = results[0];
      if (volRes['ok'] == true && volRes['data'] is Map) {
        final d = volRes['data'] as Map;
        next = next.copyWith(
          volumeLevel: (d['level'] as num?)?.round() ?? next.volumeLevel,
          muted: (d['muted'] as bool?) ?? next.muted,
        );
      }

      final mediaRes = results[1];
      if (mediaRes['ok'] == true && mediaRes['data'] is Map) {
        final d = mediaRes['data'] as Map;
        final avail = (d['available'] as bool?) ?? false;
        final title = d['title']?.toString().trim() ?? '';
        final artist = d['artist']?.toString().trim() ?? '';
        final statusStr = d['status']?.toString().trim() ?? 'stopped';
        next = next.copyWith(
          nowPlayingAvailable: avail,
          trackTitle: avail && title.isNotEmpty ? title : 'Medya oynatılmıyor',
          trackArtist: avail && artist.isNotEmpty ? artist : 'PC',
          playbackStatus: statusStr,
        );
      }

      final statsRes = results[2];
      if (statsRes['ok'] == true && statsRes['data'] is Map) {
        final d = statsRes['data'] as Map;
        final battery = d['battery'];
        int? batPct;
        bool? batPlugged;
        if (battery is Map) {
          batPct = (battery['percent'] as num?)?.round();
          batPlugged = battery['plugged_in'] as bool?;
        }
        next = next.copyWith(
          cpuPercent: (d['cpu_percent'] as num?)?.toDouble() ?? next.cpuPercent,
          ramPercent: (d['ram_percent'] as num?)?.toDouble() ??
              (d['memory_percent'] as num?)?.toDouble() ??
              next.ramPercent,
          batteryPercent: batPct,
          batteryPlugged: batPlugged,
        );
      }

      final brightRes = results[3];
      if (brightRes['ok'] == true && brightRes['data'] is Map) {
        final d = brightRes['data'] as Map;
        final val = (d['level'] as num?)?.round();
        if (val != null) {
          next = next.copyWith(brightness: val);
        }
      }

      final appsRes = results[4];
      if (appsRes['ok'] == true && appsRes['data'] is Map) {
        final d = appsRes['data'] as Map;
        final rawApps = d['apps'];
        if (rawApps is Map) {
          next = next.copyWith(
            appAliases: rawApps.keys.map((e) => e.toString()).toList()..sort(),
          );
        } else if (rawApps is List) {
          final names = <String>[];
          for (final item in rawApps) {
            if (item is Map && item['name'] != null) {
              names.add(item['name'].toString());
            } else {
              names.add(item.toString());
            }
          }
          names.sort();
          next = next.copyWith(appAliases: names);
        }
      }

      _status = next;
      notifyListeners();
      await _syncWatchMetadata();
    } catch (_) {}
  }

  @override
  void dispose() {
    unawaited(_cleanupSockets());
    super.dispose();
  }
}
