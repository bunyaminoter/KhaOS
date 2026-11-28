import 'package:flutter/material.dart';

import '../protocol/khaos_connection.dart';

class MediaTab extends StatefulWidget {
  const MediaTab({super.key, required this.connection});

  final KhaosConnection connection;

  @override
  State<MediaTab> createState() => _MediaTabState();
}

class _MediaTabState extends State<MediaTab> {
  double? _draggingVolume;
  double? _draggingBrightness;

  Future<void> _mediaCmd(String action) async {
    if (!widget.connection.isConnected) return;
    await widget.connection.callAction(action);
    await Future<void>.delayed(const Duration(milliseconds: 350));
    await widget.connection.refreshStatus();
  }

  @override
  Widget build(BuildContext context) {
    final conn = widget.connection;
    final st = conn.status;
    final connected = conn.isConnected;
    final volumeVal = _draggingVolume ?? st.volumeLevel.toDouble();
    final brightVal = _draggingBrightness ?? (st.brightness?.toDouble() ?? 70.0);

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
                    const Icon(Icons.album, size: 34),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            st.trackTitle,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
                          ),
                          Text(
                            '${st.trackArtist} • ${st.playbackStatus}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(color: Colors.white.withValues(alpha: 0.65)),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      tooltip: 'Yenile',
                      onPressed: connected ? () => conn.refreshStatus() : null,
                      icon: const Icon(Icons.refresh),
                    ),
                  ],
                ),
                const SizedBox(height: 16),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    IconButton.filledTonal(
                      iconSize: 30,
                      onPressed: connected ? () => _mediaCmd('media.previous') : null,
                      icon: const Icon(Icons.skip_previous),
                    ),
                    IconButton.filled(
                      iconSize: 38,
                      onPressed: connected ? () => _mediaCmd('media.play_pause') : null,
                      icon: Icon(st.isPlaying ? Icons.pause : Icons.play_arrow),
                    ),
                    IconButton.filledTonal(
                      iconSize: 30,
                      onPressed: connected ? () => _mediaCmd('media.next') : null,
                      icon: const Icon(Icons.skip_next),
                    ),
                    IconButton.outlined(
                      onPressed: connected ? () => _mediaCmd('media.stop') : null,
                      icon: const Icon(Icons.stop),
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
                Row(
                  children: [
                    Icon(st.muted ? Icons.volume_off : Icons.volume_up),
                    const SizedBox(width: 8),
                    Text('Ses Seviyesi: ${volumeVal.round()}%'),
                    const Spacer(),
                    TextButton.icon(
                      onPressed: connected ? () => _mediaCmd('volume.mute') : null,
                      icon: Icon(st.muted ? Icons.volume_up : Icons.volume_off, size: 18),
                      label: Text(st.muted ? 'Sesi Aç' : 'Sessize Al'),
                    ),
                  ],
                ),
                Slider(
                  value: volumeVal.clamp(0, 100),
                  min: 0,
                  max: 100,
                  divisions: 20,
                  onChanged: connected ? (v) => setState(() => _draggingVolume = v) : null,
                  onChangeEnd: connected
                      ? (v) async {
                          setState(() => _draggingVolume = null);
                          await conn.callAction('volume.set', {'level': v.round()});
                          await conn.refreshStatus();
                        }
                      : null,
                ),
                if (st.brightness != null) ...[
                  const Divider(),
                  Row(
                    children: [
                      const Icon(Icons.brightness_6),
                      const SizedBox(width: 8),
                      Text('Ekran Parlaklığı: ${brightVal.round()}%'),
                    ],
                  ),
                  Slider(
                    value: brightVal.clamp(0, 100),
                    min: 0,
                    max: 100,
                    divisions: 20,
                    onChanged: connected ? (v) => setState(() => _draggingBrightness = v) : null,
                    onChangeEnd: connected
                        ? (v) async {
                            setState(() => _draggingBrightness = null);
                            await conn.callAction('system.brightness_set', {'level': v.round()});
                            await conn.refreshStatus();
                          }
                        : null,
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        Card(
          child: SwitchListTile(
            secondary: const Icon(Icons.watch),
            title: const Text('Huawei Watch Fit 2 Medya Köprüsü'),
            subtitle: const Text(
              'Aktifken Android bildiriminde bir MediaSession yayınlar. '
              'Saatinizdeki oynat/duraklat, ileri/geri ve ses +/- tuşları doğrudan PC\'yi kontrol eder.',
            ),
            value: conn.watchBridgeEnabled,
            onChanged: (val) => conn.toggleWatchBridge(val),
          ),
        ),
      ],
    );
  }
}
