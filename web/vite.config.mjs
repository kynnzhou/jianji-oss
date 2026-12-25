import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

const local = path => fileURLToPath(new URL(path, import.meta.url));
const license = readFileSync(local('../node_modules/vue/LICENSE'), 'utf8').trim().replaceAll('\r\n', '\n');
export default defineConfig(({ mode }) => {
  const page = mode === 'workspace' ? 'workspace' : 'admin';
  return {
    root: local('./'),
    publicDir: false,
    plugins: [vue(), {
      name: 'jianji-vue-notice',
      generateBundle(_, bundle) {
        for (const file of Object.values(bundle)) {
          if (file.type === 'chunk') file.code = `/*! Vue 3\n${license}\n*/\n${file.code}`;
        }
      },
    }],
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    build: {
      outDir: local('../frontend/vendor/jianji-ui/'),
      emptyOutDir: false,
      target: 'es2020',
      lib: {
        entry: local(`./${page}/index.ts`), name: page === 'admin' ? 'JianjiAdmin' : 'JianjiWorkspace',
        formats: ['iife'], fileName: () => `${page}.js`,
      },
    },
  };
});
