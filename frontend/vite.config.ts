import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Em dev a SPA e a API respondem no mesmo host (`ryu.localhost:5173`): o Vite repassa
// `/api` para o Django mantendo o header Host, então o tenant continua sendo resolvido pelo
// subdomínio e o cookie de sessão (sem `Domain`) fica preso ao mesmo host. Em hml/prod o
// proxy do compose faz o mesmo papel.
const apiProxy = process.env.VITE_API_PROXY ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: apiProxy, changeOrigin: false },
    },
  },
  preview: {
    host: true,
    port: 4173,
    proxy: {
      "/api": { target: apiProxy, changeOrigin: false },
    },
  },
});
