// Compare in memory, including new/untracked bundles; never repair files during CI.
import { build } from 'vite';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
const configFile = fileURLToPath(new URL('./vite.config.mjs', import.meta.url));
const results = await Promise.all(['admin', 'workspace'].map(mode =>
  build({ configFile, mode, build: { write: false } })));
const lf = text => text.replaceAll('\r\n', '\n');
for (const { output } of results.flat()) {
  for (const file of output) {
    const path = join('frontend/vendor/jianji-ui', file.fileName);
    const disk = await readFile(path, 'utf8').catch(() => null);
    const generated = file.type === 'chunk' ? file.code : file.source;
    if (disk === null || lf(disk) !== lf(generated.toString())) {
      throw new Error(`${path} 与源码不一致，请执行 npm run build:ui`);
    }
  }
}
