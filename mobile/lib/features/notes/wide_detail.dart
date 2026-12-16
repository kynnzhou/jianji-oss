import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/providers.dart';
import 'editor_screen.dart';

class WideDetail extends ConsumerWidget {
  const WideDetail({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final selected = ref.watch(selectedNoteProvider);
    if (selected == null) {
      return Center(
        child: Text('选择或新建一篇笔记', style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant)),
      );
    }
    final selection = ref.read(selectedNoteProvider.notifier);
    return EditorScreen(
      key: ValueKey(selected.key),
      noteId: selected.id,
      onCreated: (id) => selection.created(selected, id),
      embedded: true,
      onClose: selection.close,
    );
  }
}
