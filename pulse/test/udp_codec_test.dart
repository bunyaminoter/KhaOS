import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:khaos_pulse/protocol/udp_codec.dart';

void main() {
  test('UdpCodec encodes KH binary MOVE, SCROLL, and BUTTON packets little-endian', () {
    final codec = UdpCodec('a1b2c3d4e5f60718');

    final move = codec.encodeMove(-12, 340);
    expect(move.length, 18);
    expect(move[0], 0x4B); // 'K'
    expect(move[1], 0x48); // 'H'
    expect(move[2], 1); // version
    expect(move[3], UdpCodec.typeMove);
    expect(move.sublist(4, 12), [0xa1, 0xb2, 0xc3, 0xd4, 0xe5, 0xf6, 0x07, 0x18]);

    final bdMove = ByteData.sublistView(move);
    expect(bdMove.getUint16(12, Endian.little), 0); // seq 0
    expect(bdMove.getInt16(14, Endian.little), -12);
    expect(bdMove.getInt16(16, Endian.little), 340);

    final scroll = codec.encodeScroll(0, -3);
    expect(scroll.length, 18);
    expect(scroll[3], UdpCodec.typeScroll);
    final bdScroll = ByteData.sublistView(scroll);
    expect(bdScroll.getUint16(12, Endian.little), 1); // seq 1
    expect(bdScroll.getInt16(14, Endian.little), 0);
    expect(bdScroll.getInt16(16, Endian.little), -3);

    final btn = codec.encodeButton(UdpCodec.buttonRight, UdpCodec.stateClick);
    expect(btn.length, 16);
    expect(btn[3], UdpCodec.typeButton);
    expect(btn[14], UdpCodec.buttonRight);
    expect(btn[15], UdpCodec.stateClick);
  });

  test('UdpCodec rejects invalid session hex length', () {
    expect(() => UdpCodec('1234'), throwsArgumentError);
  });
}
