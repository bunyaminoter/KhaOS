import 'package:flutter/material.dart';

import '../models/connection_config.dart';
import '../protocol/khaos_connection.dart';

class SystemTab extends StatefulWidget {
  const SystemTab({
    super.key,
    required this.connection,
    required this.onSaveAndConnect,
  });

  final KhaosConnection connection;
  final Future<void> Function(ConnectionConfig config) onSaveAndConnect;

  @override
  State<SystemTab> createState() => _SystemTabState();
}

class _SystemTabState extends State<SystemTab> {
  late final TextEditingController _hostCtrl;
  late final TextEditingController _wsPortCtrl;
  late final TextEditingController _brainPortCtrl;
  late final TextEditingController _tokenCtrl;
  double _touchSens = 1.5;
  double _airSens = 18.0;
  bool _obscureToken = true;
  bool _syncedFromStore = false;

  @override
  void initState() {
    super.initState();
    final cfg = widget.connection.config;
    _hostCtrl = TextEditingController(text: cfg.host);
    _wsPortCtrl = TextEditingController(text: cfg.wsPort.toString());
    _brainPortCtrl = TextEditingController(text: cfg.brainPort.toString());
    _tokenCtrl = TextEditingController(text: cfg.token);
    _touchSens = cfg.touchSensitivity;
    _airSens = cfg.airMouseSensitivity;
    widget.connection.addListener(_syncInitial);
  }

  void _syncInitial() {
    if (_syncedFromStore) return;
    final cfg = widget.connection.config;
    if (cfg.token.isNotEmpty || cfg.host != '192.168.31.141') {
      _hostCtrl.text = cfg.host;
      _wsPortCtrl.text = cfg.wsPort.toString();
      _brainPortCtrl.text = cfg.brainPort.toString();
      _tokenCtrl.text = cfg.token;
      _touchSens = cfg.touchSensitivity;
      _airSens = cfg.airMouseSensitivity;
      _syncedFromStore = true;
    }
  }

  Future<void> _confirmDangerous(String title, String action, [Map<String, dynamic>? extra]) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: const Text('Bu işlemi PC üzerinde çalıştırmak istediğinize emin misiniz?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('İptal')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Evet')),
        ],
      ),
    );
    if (confirmed == true && widget.connection.isConnected) {
      await widget.connection.callAction(action, {'confirm': true, ...?extra});
    }
  }

  Future<void> _submitConfig() async {
    final cfg = ConnectionConfig(
      host: _hostCtrl.text.trim(),
      wsPort: int.tryParse(_wsPortCtrl.text.trim()) ?? 8765,
      brainPort: int.tryParse(_brainPortCtrl.text.trim()) ?? 8767,
      token: _tokenCtrl.text.trim(),
      touchSensitivity: _touchSens,
      airMouseSensitivity: _airSens,
    );
    _syncedFromStore = true;
    await widget.onSaveAndConnect(cfg);
  }

  @override
  void dispose() {
    widget.connection.removeListener(_syncInitial);
    _hostCtrl.dispose();
    _wsPortCtrl.dispose();
    _brainPortCtrl.dispose();
    _tokenCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final conn = widget.connection;
    final st = conn.status;
    final connected = conn.isConnected;

    return ListView(
      padding: const EdgeInsets.all(14),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Text('PC Durumu', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                    const Spacer(),
                    IconButton(
                      onPressed: connected ? () => conn.refreshStatus() : null,
                      icon: const Icon(Icons.refresh),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(child: _StatTile(label: 'CPU', value: '${st.cpuPercent.toStringAsFixed(1)}%')),
                    Expanded(child: _StatTile(label: 'RAM', value: '${st.ramPercent.toStringAsFixed(1)}%')),
                    Expanded(
                      child: _StatTile(
                        label: 'Pil',
                        value: st.batteryPercent != null
                            ? '${st.batteryPercent}%${st.batteryPlugged == true ? ' ⚡' : ''}'
                            : 'Yok',
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        if (st.appAliases.isNotEmpty) ...[
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text('Uygulamalar', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: st.appAliases
                        .map(
                          (app) => ActionChip(
                            avatar: const Icon(Icons.launch, size: 16),
                            label: Text(app),
                            onPressed: connected
                                ? () => conn.callAction('apps.open', {'name': app})
                                : null,
                          ),
                        )
                        .toList(),
                  ),
                ],
              ),
            ),
          ),
        ],
        const SizedBox(height: 12),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('Güç Kontrolleri', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    OutlinedButton.icon(
                      onPressed: connected ? () => conn.callAction('system.lock') : null,
                      icon: const Icon(Icons.lock),
                      label: const Text('Kilitle'),
                    ),
                    OutlinedButton.icon(
                      onPressed: connected
                          ? () => _confirmDangerous('Uyku Modu', 'system.sleep')
                          : null,
                      icon: const Icon(Icons.bedtime),
                      label: const Text('Uyku'),
                    ),
                    OutlinedButton.icon(
                      onPressed: connected
                          ? () => _confirmDangerous('PC Kapat (60s)', 'system.shutdown', {'delay_s': 60})
                          : null,
                      icon: const Icon(Icons.power_settings_new),
                      label: const Text('Kapat'),
                    ),
                    TextButton(
                      onPressed: connected ? () => conn.callAction('system.cancel_shutdown') : null,
                      child: const Text('Kapatmayı İptal Et'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('Bağlantı & Hassasiyet', style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                const SizedBox(height: 12),
                TextField(
                  controller: _hostCtrl,
                  decoration: const InputDecoration(
                    labelText: 'PC IP Adresi',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _wsPortCtrl,
                        keyboardType: TextInputType.number,
                        decoration: const InputDecoration(
                          labelText: 'Core WS Port',
                          border: OutlineInputBorder(),
                          isDense: true,
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: TextField(
                        controller: _brainPortCtrl,
                        keyboardType: TextInputType.number,
                        decoration: const InputDecoration(
                          labelText: 'Brain HTTP Port',
                          border: OutlineInputBorder(),
                          isDense: true,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: _tokenCtrl,
                  obscureText: _obscureToken,
                  decoration: InputDecoration(
                    labelText: 'KhaOS Auth Token (config.json)',
                    border: const OutlineInputBorder(),
                    isDense: true,
                    suffixIcon: IconButton(
                      icon: Icon(_obscureToken ? Icons.visibility : Icons.visibility_off),
                      onPressed: () => setState(() => _obscureToken = !_obscureToken),
                    ),
                  ),
                ),
                const SizedBox(height: 10),
                Text('Touchpad Hassasiyeti: ${_touchSens.toStringAsFixed(1)}x'),
                Slider(
                  value: _touchSens.clamp(0.5, 4.0),
                  min: 0.5,
                  max: 4.0,
                  divisions: 14,
                  onChanged: (v) => setState(() => _touchSens = v),
                ),
                Text('Air-Mouse Hassasiyeti: ${_airSens.round()}'),
                Slider(
                  value: _airSens.clamp(5, 40),
                  min: 5,
                  max: 40,
                  divisions: 14,
                  onChanged: (v) => setState(() => _airSens = v),
                ),
                const SizedBox(height: 6),
                SizedBox(
                  width: double.infinity,
                  child: FilledButton.icon(
                    onPressed: _submitConfig,
                    icon: const Icon(Icons.save),
                    label: const Text('Kaydet ve Bağlan'),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _StatTile extends StatelessWidget {
  const _StatTile({required this.label, required this.value});
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Text(value, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
        const SizedBox(height: 2),
        Text(label, style: TextStyle(fontSize: 12, color: Colors.white.withValues(alpha: 0.6))),
      ],
    );
  }
}
