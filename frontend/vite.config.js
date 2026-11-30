import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // Listen on all network interfaces, not just localhost, so other
    // machines on the LAN can reach this dev server via the server's own
    // IP (e.g. http://10.3.105.21:5173) - plain `localhost` only accepts
    // connections from the machine itself.
    host: true,
    // Vite's dev server otherwise rejects requests whose Host header isn't
    // localhost/the bound IP (DNS-rebinding protection) - needed now that
    // the Caddy HTTPS reverse proxy (see deploy/Caddyfile.lan-https)
    // forwards this hostname's traffic here. brain.fv.com itself no
    // longer reaches this dev server at all - Caddy now serves the real
    // production build (frontend/dist/) directly for that hostname;
    // braindev.fv.com is the one kept pointed at this live dev server.
    allowedHosts: ['braindev.fv.com'],
    // Makes the dev server and the local backend look same-origin to the
    // browser, so the auth session cookie works locally without needing
    // HTTPS - see SETUP.md. Only used when VITE_API_BASE is unset (local
    // dev); production talks to the real cross-origin backend URL instead.
    //
    // Points at port 8002 - a SEPARATE backend process from the prod one
    // on 8001, started with its own APP_DATA_ROOT (see src/paths.py and
    // SETUP.md) so dev work never reads or writes the real database/data
    // folder. 8001 stays untouched by anything done here.
    proxy: {
      '/api': 'http://localhost:8002',
      '/auth': 'http://localhost:8002',
      '/admin': 'http://localhost:8002',
    },
  },
})
