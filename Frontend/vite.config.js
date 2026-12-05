import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { VitePWA } from 'vite-plugin-pwa';

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['icon.svg', 'apple-touch-icon.png'],
      manifest: {
        name: 'Product Finder Pro',
        short_name: 'Product Finder',
        description: 'Search products, prices and stock across your Telegram channels',
        theme_color: '#0b1220',
        background_color: '#0b1220',
        display: 'standalone',
        id: '/',
        lang: 'en-IN',
        categories: ['shopping', 'business', 'productivity'],
        orientation: 'any',
        start_url: '/?source=pwa',
        scope: '/',
        icons: [
          { src: '/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
          { src: '/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          { src: '/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      // the app shell is cached (opens instantly); prices and photos are always live
      workbox: { navigateFallbackDenylist: [/^\/auth/, /^\/rest/], runtimeCaching: [] },
    }),
  ],
  build: { sourcemap: false, target: 'es2020' },
});
