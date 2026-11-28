import 'package:flutter_test/flutter_test.dart';
import 'package:khaos_pulse/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('KhaosPulseApp renders navigation tabs without crashing', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await tester.pumpWidget(const KhaosPulseApp(autoConnect: false));
    await tester.pumpAndSettle();

    expect(find.text('KhaOS Pulse'), findsOneWidget);
    expect(find.text('Touchpad'), findsOneWidget);
    expect(find.text('Medya & Saat'), findsOneWidget);
    expect(find.text('Asistan'), findsOneWidget);
    expect(find.text('Sistem'), findsOneWidget);
  });
}
