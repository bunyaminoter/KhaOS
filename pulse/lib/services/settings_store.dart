import 'package:shared_preferences/shared_preferences.dart';

import '../models/connection_config.dart';

class SettingsStore {
  static const _kHost = 'khaos_host';
  static const _kWsPort = 'khaos_ws_port';
  static const _kBrainPort = 'khaos_brain_port';
  static const _kToken = 'khaos_token';
  static const _kTouchSens = 'khaos_touch_sens';
  static const _kAirSens = 'khaos_air_sens';

  Future<ConnectionConfig> load() async {
    final prefs = await SharedPreferences.getInstance();
    return ConnectionConfig(
      host: prefs.getString(_kHost) ?? '192.168.31.141',
      wsPort: prefs.getInt(_kWsPort) ?? 8765,
      brainPort: prefs.getInt(_kBrainPort) ?? 8767,
      token: prefs.getString(_kToken) ?? '',
      touchSensitivity: prefs.getDouble(_kTouchSens) ?? 1.5,
      airMouseSensitivity: prefs.getDouble(_kAirSens) ?? 18.0,
    );
  }

  Future<void> save(ConnectionConfig config) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_kHost, config.host.trim());
    await prefs.setInt(_kWsPort, config.wsPort);
    await prefs.setInt(_kBrainPort, config.brainPort);
    await prefs.setString(_kToken, config.token.trim());
    await prefs.setDouble(_kTouchSens, config.touchSensitivity);
    await prefs.setDouble(_kAirSens, config.airMouseSensitivity);
  }
}
