import { build } from 'vite';
import { fileURLToPath } from 'node:url';
const configFile = fileURLToPath(new URL('./vite.config.mjs', import.meta.url));
const watch = process.argv.includes('--watch') ? {} : null;
await Promise.all(['admin', 'workspace'].map(mode => build({ configFile, mode, build: { watch } })));
