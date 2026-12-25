/// 速记浮层的小部件（Round49 从 quick_capture_page.dart 拆出，守 300 行规则）：
/// 标签/笔记本胶囊与麦克风录音按钮。无内部状态，全部由入参驱动。
library;

import 'package:material_ui/material_ui.dart';

import '../../core/theme.dart';

/// 胶囊：标签（on = 强调色描边）或笔记本选择入口（onTap）。
Widget captureChip(String label, ColorScheme scheme, {bool on = false, VoidCallback? onTap}) => InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: on ? scheme.primary : scheme.outlineVariant),
          color: on ? scheme.primary.withValues(alpha: .1) : null,
        ),
        child: Text(label, style: TextStyle(fontSize: JianjiType.caption, color: on ? scheme.primary : scheme.onSurfaceVariant)),
      ),
    );

/// 麦克风按钮：录音中显示红色停止钮，转写中显示转圈。
Widget captureMicButton(ColorScheme scheme,
        {required bool recording, required bool transcribing, required VoidCallback onTap}) =>
    InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: onTap,
      child: Container(
        width: 44,
        height: 44,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: recording ? JianjiTokens.danger : scheme.primary.withValues(alpha: .1),
        ),
        child: transcribing
            ? Padding(padding: const EdgeInsets.all(10), child: CircularProgressIndicator(strokeWidth: 2, color: scheme.primary))
            : Icon(recording ? Icons.stop : Icons.mic, size: 17, color: recording ? Colors.white : scheme.primary),
      ),
    );
