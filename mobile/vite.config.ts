import { readdirSync, existsSync } from 'node:fs';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// The public tree contains no voice recordings. Only expose preview buttons for supplied files.
const directory = new URL('./public/voice-previews/', import.meta.url);
const previews = existsSync(directory)
  ? readdirSync(directory).filter(name => /^[a-z0-9_-]+[.]mp3$/.test(name)).map(name => name.slice(0, -4))
  : [];

export default defineConfig(({ command }) => ({
  define: { __VOICE_PREVIEWS__: JSON.stringify(
    command === 'serve' && process.env.MINDMATE_MOCK_VOICE_PREVIEWS === '1' ? ['cedar', 'ash'] : previews
  ) },
  plugins: [react(), tailwindcss()],
  server: {
    host: '0.0.0.0',
    port: 3000,
    strictPort: true,
  },
}));
