import 'dart:async';

import 'package:flutter/material.dart';

import '../models/connection_config.dart';
import '../protocol/khaos_connection.dart';
import '../services/settings_store.dart';
import 'assistant_tab.dart';
import 'media_tab.dart';
import 'system_tab.dart';
import 'touchpad_tab.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, this.autoConnect = true});

  final bool autoConnect;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final KhaosConnection _connection = KhaosConnection();
  final SettingsStore _store = SettingsStore();
  int _tabIndex = 0;

  @override
  void initState() {
    super.initState();
    _connection.addListener(_onConnectionChanged);
    _initConfig();
  }

  Future<void> _initConfig() async {
    if (widget.autoConnect) {
      unawaited(_connection.toggleWatchBridge(true));
    }
    final cfg = await _store.load();
    if (!mounted) return;
    _connection.updateLocalConfig(cfg);
    if (widget.autoConnect && cfg.host.isNotEmpty && cfg.token.isNotEmpty) {
      await _connection.connect(cfg);
    }
  }

  void _onConnectionChanged() {
    if (mounted) setState(() {});
  }

  Future<void> _saveAndConnect(ConnectionConfig cfg) async {
    await _store.save(cfg);
    await _connection.connect(cfg);
  }

  @override
  void dispose() {
    _connection.removeListener(_onConnectionChanged);
    _connection.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final state = _connection.state;
    final (badgeColor, badgeText) = switch (state) {
      ConnectionStateKind.connected => (const Color(0xFF22C55E), 'Bağlı'),
      ConnectionStateKind.connecting => (const Color(0xFFF59E0B), 'Bağlanıyor'),
      ConnectionStateKind.disconnected => (const Color(0xFF6B7280), 'Bağlı Değil'),
    };

    final pages = [
      TouchpadTab(connection: _connection),
      MediaTab(connection: _connection),
      AssistantTab(connection: _connection),
      SystemTab(connection: _connection, onSaveAndConnect: _saveAndConnect),
    ];

    return Scaffold(
      appBar: AppBar(
        title: Row(
          children: [
            const Text(
              'KhaOS Pulse',
              style: TextStyle(fontWeight: FontWeight.bold),
            ),
            const SizedBox(width: 10),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: badgeColor.withValues(alpha: 0.16),
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: badgeColor.withValues(alpha: 0.5)),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.circle, size: 8, color: badgeColor),
                  const SizedBox(width: 6),
                  Text(
                    badgeText,
                    style: TextStyle(fontSize: 12, color: badgeColor),
                  ),
                ],
              ),
            ),
          ],
        ),
        actions: [
          if (state == ConnectionStateKind.connected)
            IconButton(
              tooltip: 'Bağlantıyı Kes',
              icon: const Icon(Icons.link_off),
              onPressed: () => _connection.disconnect(),
            )
          else
            IconButton(
              tooltip: 'Bağlan',
              icon: const Icon(Icons.link),
              onPressed: state == ConnectionStateKind.connecting
                  ? null
                  : () {
                      if (_connection.config.token.isEmpty) {
                        setState(() => _tabIndex = 3);
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(
                            content: Text('Lütfen Sistem sekmesinden Auth Token girin.'),
                          ),
                        );
                      } else {
                        _connection.connect(_connection.config);
                      }
                    },
            ),
        ],
      ),
      body: Column(
        children: [
          if (_connection.lastError != null)
            MaterialBanner(
              backgroundColor: const Color(0xFF2B1A1D),
              content: Text(
                _connection.lastError!,
                style: const TextStyle(fontSize: 12, color: Color(0xFFFCA5A5)),
              ),
              actions: [
                TextButton(
                  onPressed: () => setState(() => _tabIndex = 3),
                  child: const Text('Ayarlar'),
                ),
              ],
            ),
          Expanded(
            child: IndexedStack(
              index: _tabIndex,
              children: pages,
            ),
          ),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tabIndex,
        onDestinationSelected: (idx) => setState(() => _tabIndex = idx),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.touch_app_outlined),
            selectedIcon: Icon(Icons.touch_app),
            label: 'Touchpad',
          ),
          NavigationDestination(
            icon: Icon(Icons.music_note_outlined),
            selectedIcon: Icon(Icons.music_note),
            label: 'Medya & Saat',
          ),
          NavigationDestination(
            icon: Icon(Icons.mic_none),
            selectedIcon: Icon(Icons.mic),
            label: 'Asistan',
          ),
          NavigationDestination(
            icon: Icon(Icons.settings_outlined),
            selectedIcon: Icon(Icons.settings),
            label: 'Sistem',
          ),
        ],
      ),
    );
  }
}
