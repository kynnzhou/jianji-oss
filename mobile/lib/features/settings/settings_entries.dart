part of 'settings_screen.dart';

Widget _settingsGroup(ColorScheme scheme, String title, List<Widget> rows) =>
    Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(10, 10, 10, 4),
            child: Text(
              title,
              style: TextStyle(
                fontSize: JianjiType.caption,
                fontWeight: FontWeight.w700,
                letterSpacing: .05,
                color: scheme.onSurfaceVariant,
              ),
            ),
          ),
          ...rows,
        ],
      ),
    );

Widget _settingsEntry(
  ColorScheme scheme, {
  required IconData icon,
  required String title,
  required String desc,
  required VoidCallback onTap,
}) => Material(
  color: scheme.surfaceContainerLowest,
  child: InkWell(
    onTap: onTap,
    child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 13),
      decoration: BoxDecoration(
        border: Border(
          bottom: BorderSide(color: scheme.outline.withValues(alpha: 0.10)),
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 34,
            height: 34,
            decoration: BoxDecoration(
              color: scheme.secondaryContainer,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Icon(icon, size: 20, color: scheme.primary),
          ),
          const SizedBox(width: 13),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: const TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 1),
                Text(
                  desc,
                  style: TextStyle(
                    fontSize: JianjiType.caption,
                    color: scheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          Icon(Icons.chevron_right, size: 18, color: scheme.outline),
        ],
      ),
    ),
  ),
);
