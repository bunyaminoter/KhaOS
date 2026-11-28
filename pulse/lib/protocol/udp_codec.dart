import 'dart:typed_data';

class UdpCodec {
  UdpCodec(String sessionHex) : sessionBytes = _parseSessionHex(sessionHex);

  static const int version = 1;
  static const int typeMove = 0x01;
  static const int typeScroll = 0x02;
  static const int typeButton = 0x03;

  static const int buttonLeft = 0;
  static const int buttonRight = 1;
  static const int buttonMiddle = 2;

  static const int stateUp = 0;
  static const int stateDown = 1;
  static const int stateClick = 2;
  static const int stateDouble = 3;

  final Uint8List sessionBytes;
  int _seq = 0;

  int nextSeq() {
    final current = _seq;
    _seq = (_seq + 1) & 0xFFFF;
    return current;
  }

  static Uint8List _parseSessionHex(String hex) {
    if (hex.length != 16) {
      throw ArgumentError('UDP session hex must be 16 characters, got ${hex.length}');
    }
    final bytes = Uint8List(8);
    for (var i = 0; i < 8; i++) {
      bytes[i] = int.parse(hex.substring(i * 2, i * 2 + 2), radix: 16);
    }
    return bytes;
  }

  void _writeHeader(ByteData bd, int pktType, int seq) {
    bd.setUint8(0, 0x4B); // 'K'
    bd.setUint8(1, 0x48); // 'H'
    bd.setUint8(2, version);
    bd.setUint8(3, pktType);
    for (var i = 0; i < 8; i++) {
      bd.setUint8(4 + i, sessionBytes[i]);
    }
    bd.setUint16(12, seq & 0xFFFF, Endian.little);
  }

  Uint8List encodeMove(int dx, int dy, {int? seq}) {
    final bd = ByteData(18);
    _writeHeader(bd, typeMove, seq ?? nextSeq());
    bd.setInt16(14, dx.clamp(-32768, 32767), Endian.little);
    bd.setInt16(16, dy.clamp(-32768, 32767), Endian.little);
    return bd.buffer.asUint8List();
  }

  Uint8List encodeScroll(int dx, int dy, {int? seq}) {
    final bd = ByteData(18);
    _writeHeader(bd, typeScroll, seq ?? nextSeq());
    bd.setInt16(14, dx.clamp(-32768, 32767), Endian.little);
    bd.setInt16(16, dy.clamp(-32768, 32767), Endian.little);
    return bd.buffer.asUint8List();
  }

  Uint8List encodeButton(int button, int state, {int? seq}) {
    final bd = ByteData(16);
    _writeHeader(bd, typeButton, seq ?? nextSeq());
    bd.setUint8(14, button & 0xFF);
    bd.setUint8(15, state & 0xFF);
    return bd.buffer.asUint8List();
  }
}
