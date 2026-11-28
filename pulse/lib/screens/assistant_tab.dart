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

class _AssistantTabState extends State<AssistantTab> {
  final TextEditingController _inputCtrl = TextEditingController();
  final List<_ChatEntry> _messages = [];
  bool _busy = false;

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
    _inputCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final showConfirmButtons = _messages.isNotEmpty &&
        !_messages.last.fromUser &&
        _messages.last.text.contains('Onaylıyor musun');

    return Padding(
      padding: const EdgeInsets.all(14),
      child: Column(
        children: [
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
                iconSize: 28,
                tooltip: 'Bas-Konuş',
                onPressed: _busy ? null : _startVoice,
                icon: _busy
                    ? const SizedBox(
                        width: 22,
                        height: 22,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.mic),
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
