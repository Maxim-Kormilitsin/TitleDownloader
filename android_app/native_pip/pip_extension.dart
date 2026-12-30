import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

class PipExtension extends FletExtension {
  @override
  FletService? createService(Control control) {
    switch (control.type) {
      case "TitlePip":
        return TitlePipService(control: control);
      default:
        return null;
    }
  }
}

class TitlePipService extends FletService {
  static const MethodChannel _channel = MethodChannel("com.titledownloader/pip");

  TitlePipService({required super.control});

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invokeMethod);
    _channel.setMethodCallHandler((call) async {
      if (call.method == "onPipChanged") {
        final active = call.arguments == true;
        control.triggerEvent("change", active);
      }
      return null;
    });
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) {
      return false;
    }
    try {
      switch (name) {
        case "is_supported":
          return await _channel.invokeMethod<bool>("is_supported") ?? false;
        case "is_in_pip":
          return await _channel.invokeMethod<bool>("is_in_pip") ?? false;
        case "enter_pip":
          final map = args is Map ? args : const {};
          return await _channel.invokeMethod<bool>("enter_pip", {
                "width": map["width"] ?? 16,
                "height": map["height"] ?? 9,
              }) ??
              false;
        case "scan_media":
          final map = args is Map ? args : const {};
          return await _channel.invokeMethod<bool>("scan_media", {
                "path": map["path"] ?? "",
              }) ??
              false;
        default:
          return false;
      }
    } catch (_) {
      return false;
    }
  }

  @override
  void dispose() {
    _channel.setMethodCallHandler(null);
    control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }
}
