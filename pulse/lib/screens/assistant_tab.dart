import 'dart:async';

import 'package:flutter/material.dart';

import '../protocol/khaos_connection.dart';
import '../services/native_bridge.dart';

class _ChatEntry {
  const _ChatEntry({required this.fromUser, required this.text});
  final bool fromUser;
  final String text;
}

class AssistantTab extends StatefulWidget {
  const AssistantTab({super.key, required this.connection});

  final KhaosConnection connection;

  @override
  State<AssistantTab> createState() => _AssistantTabState();
}

class _AssistantTabState extends State<AssistantTab> with WidgetsBindingObserver {
  final TextEditingController _inputCtrl = TextEditingController();
  final List<_ChatEntry> _messages = [];
  bool _busy = false;
  bool _watchConnected = false;
  bool _watchNeedsPermission = false;
  String _watchName = '';
  String _bondedWatchName = '';
  bool _ttsReady = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _refreshWatchInfo();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      unawaited(_refreshWatchInfo());
    }
  }

  Future<void> _refreshWatchInfo() async {
    final info = await NativeBridge.getBluetoothWatchInfo();
    if (!mounted) return;
    setState(() {
      _watchConnected = info['connected'] == true;
      _watchNeedsPermission = info['needsPermission'] == true;
      _watchName = info['name']?.toString() ?? '';
      _bondedWatchName = info['bondedWatchName']?.toString() ?? '';
      _ttsReady = info['ttsReady'] == true;
    });
  }

  Future<void> _testWatchSpeaker() async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final spoken = await NativeBridge.speakOnWatch(
        'KhaOS saat sesi hazır. Onaylıyor musun?',
        keepScoOpen: true,
        playReadyBeep: true,
      );
      if (!spoken) {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Saat hoparlörüne ulaşılamadı (HFP ses bağlantısını kontrol edin)'),
          ),
        );
        return;
      }

      final cap = await NativeBridge.recordWatchAudio(
        keepScoOpen: true,
        isConfirmation: true,
      );
      final gotSpeech = cap?['gotSpeech'] == true;
      final peakRms = (cap?['peakRms'] as num?)?.toInt() ?? 0;
      final usedWatchMic = cap?['usedWatchMic'] == true;

      if (gotSpeech || peakRms >= 35) {
        await NativeBridge.speakOnWatch(
          'Onay alındı, saat mikrofonu ve hoparlörü çalışıyor.',
          keepScoOpen: false,
          playReadyBeep: false,
        );
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              usedWatchMic
                  ? 'Saat hoparlörü ve mikrofonu doğrulandı (RMS: $peakRms)'
                  : 'Hoparlör çaldı, cevap mikrofonu telefon üzerinden alındı (RMS: $peakRms)',
            ),
          ),
        );
      } else {
        await NativeBridge.speakOnWatch(
          'Ses algılanamadı.',
          keepScoOpen: false,
          playReadyBeep: false,
        );
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Saat hoparlörü çalıştı ancak mikrofon sesi algılanamadı'),
          ),
        );
      }
    } finally {
      await NativeBridge.endWatchAudioSession();
      if (mounted) {
        setState(() => _busy = false);
      }
      unawaited(_refreshWatchInfo());
    }
  }

  Future<void> _sendText(String text) async {
    final trimmed = text.trim();
    if (trimmed.isEmpty || _busy) return;

    setState(() {
      _busy = true;
      _messages.add(_ChatEntry(fromUser: true, text: trimmed));
    });
    _inputCtrl.clear();

    final reply = await widget.connection.askBrain(trimmed);
    if (!mounted) return;
    setState(() {
      _messages.add(_ChatEntry(fromUser: false, text: reply));
      _busy = false;
    });
    await widget.connection.refreshStatus();
  }

  Future<void> _startWatchVoice() async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final res = await widget.connection.triggerWatchVoiceCommand();
      if (!mounted) return;
      final transcript = res['transcript'] ?? '';
      final reply = res['reply'] ?? 'Tamam.';
      final confirmTranscript = res['confirmTranscript'] ?? '';
      final confirmReply = res['confirmReply'] ?? '';
      final usedWatch = res['usedWatchMic'] == 'true';
      final icon = usedWatch ? '⌚' : '🎤';
      setState(() {
        if (transcript.isNotEmpty) {
          _messages.add(_ChatEntry(fromUser: true, text: '$icon $transcript'));
        }
        _messages.add(_ChatEntry(fromUser: false, text: reply));
        if (confirmTranscript.isNotEmpty) {
          _messages.add(_ChatEntry(fromUser: true, text: '$icon $confirmTranscript'));
        }
        if (confirmReply.isNotEmpty) {
          _messages.add(_ChatEntry(fromUser: false, text: confirmReply));
        }
      });
    } catch (err) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Saat mikrofonu hatası: $err')),
      );
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
      unawaited(_refreshWatchInfo());
    }
  }

  Future<void> _startVoice() async {
    if (_busy) return;
    try {
      final recognized = await NativeBridge.startVoiceRecognition();
      if (recognized != null && recognized.trim().isNotEmpty) {
        await _sendText(recognized);
      }
    } catch (err) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Ses tanıma başlatılamadı: $err')),
      );
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _inputCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final showConfirmButtons = _messages.isNotEmpty &&
        !_messages.last.fromUser &&
        _messages.last.text.contains('Onaylıyor musun');

    final hasBondedOnly = !_watchConnected && _bondedWatchName.isNotEmpty;
    final watchIconColor = _watchConnected
        ? const Color(0xFF22C55E)
        : (hasBondedOnly ? const Color(0xFFF59E0B) : Colors.white54);
    final watchTitle = _watchConnected
        ? 'Saat HFP Hazır ($_watchName)'
        : (hasBondedOnly
            ? '$_bondedWatchName (HFP Bağlı Değil)'
            : 'Saat Mikrofonu (Bluetooth SCO)');
    final watchSubtitle = _watchConnected
        ? (_ttsReady
            ? 'Saatten konuş veya Ses Testi ile kontrol et'
            : 'Saat HFP bağlı (TTS hazırlanıyor...)')
        : (hasBondedOnly
            ? 'Saat mikrofonu ve sesi için Bluetooth ayarlarından saat sesini bağlayın'
            : (_watchNeedsPermission
                ? "Bluetooth izni için Saatten Konuş'a dokunun"
                : 'Saat HFP mikrofonu algılanmadı (yenilemeyi deneyin)'));

    return Padding(
      padding: const EdgeInsets.all(14),
      child: Column(
        children: [
          Card(
            margin: const EdgeInsets.only(bottom: 10),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(
                        Icons.watch,
                        color: watchIconColor,
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              watchTitle,
                              style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                            ),
                            Text(
                              watchSubtitle,
                              style: TextStyle(fontSize: 11, color: Colors.white.withValues(alpha: 0.65)),
                            ),
                          ],
                        ),
                      ),
                      IconButton(
                        tooltip: 'Yenile',
                        onPressed: _refreshWatchInfo,
                        icon: const Icon(Icons.refresh, size: 18),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      if (_watchConnected)
                        OutlinedButton.icon(
                          onPressed: _busy ? null : _testWatchSpeaker,
                          icon: const Icon(Icons.volume_up, size: 16),
                          label: const Text('Ses Testi'),
                        )
                      else if (hasBondedOnly) ...[
                        OutlinedButton.icon(
                          onPressed: () => NativeBridge.openBluetoothSettings(),
                          icon: const Icon(Icons.bluetooth, size: 16),
                          label: const Text('Bluetooth'),
                        ),
                        OutlinedButton.icon(
                          onPressed: _busy ? null : _testWatchSpeaker,
                          icon: const Icon(Icons.volume_up, size: 16),
                          label: const Text('Ses Testi'),
                        ),
                      ],
                      FilledButton.tonalIcon(
                        onPressed: _busy ? null : _startWatchVoice,
                        icon: const Icon(Icons.mic, size: 18),
                        label: const Text('Saatten Konuş'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              ActionChip(
                label: const Text('Ses seviyesi kaç?'),
                onPressed: _busy ? null : () => _sendText('Ses seviyesi kaç?'),
              ),
              ActionChip(
                label: const Text('Şu an ne çalıyor?'),
                onPressed: _busy ? null : () => _sendText('Şu an ne çalıyor?'),
              ),
              ActionChip(
                label: const Text('Bilgisayarın durumu'),
                onPressed: _busy ? null : () => _sendText('Bilgisayarın durumu nasıl?'),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Expanded(
            child: _messages.isEmpty
                ? Center(
                    child: Text(
                      'Mikrofona dokunup Türkçe konuşun veya yazın.\n'
                      '(PC\'de KhaOS Brain HTTP köprüsü :8767 açık olmalıdır.)',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.white.withValues(alpha: 0.55)),
                    ),
                  )
                : ListView.builder(
                    itemCount: _messages.length,
                    itemBuilder: (context, idx) {
                      final m = _messages[idx];
                      return Align(
                        alignment: m.fromUser ? Alignment.centerRight : Alignment.centerLeft,
                        child: Container(
                          margin: const EdgeInsets.symmetric(vertical: 4),
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                          constraints: const BoxConstraints(maxWidth: 310),
                          decoration: BoxDecoration(
                            color: m.fromUser
                                ? Theme.of(context).colorScheme.primary.withValues(alpha: 0.22)
                                : const Color(0xFF161B22),
                            borderRadius: BorderRadius.circular(14),
                            border: Border.all(color: const Color(0xFF262C36)),
                          ),
                          child: Text(m.text),
                        ),
                      );
                    },
                  ),
          ),
          if (showConfirmButtons) ...[
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: FilledButton.icon(
                    onPressed: _busy ? null : () => _sendText('evet'),
                    icon: const Icon(Icons.check),
                    label: const Text('Evet, Onayla'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _busy ? null : () => _sendText('hayır'),
                    icon: const Icon(Icons.close),
                    label: const Text('Hayır, İptal'),
                  ),
                ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Row(
            children: [
              IconButton.filled(
                iconSize: 26,
                tooltip: 'Telefon Mikrofonu',
                onPressed: _busy ? null : _startVoice,
                icon: _busy
                    ? const SizedBox(
                        width: 20,
                        height: 20,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.mic),
              ),
              const SizedBox(width: 6),
              IconButton.filledTonal(
                iconSize: 24,
                tooltip: 'Saatten Konuş (Watch Fit 2)',
                onPressed: _busy ? null : _startWatchVoice,
                icon: const Icon(Icons.watch),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: TextField(
                  controller: _inputCtrl,
                  decoration: const InputDecoration(
                    hintText: 'KhaOS Brain\'e komut yaz...',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                  onSubmitted: _sendText,
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filledTonal(
                onPressed: _busy ? null : () => _sendText(_inputCtrl.text),
                icon: const Icon(Icons.send),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
