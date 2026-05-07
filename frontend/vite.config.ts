import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

const BACKEND = "http://127.0.0.1:8000";
// Top-level backend paths. Each is proxied to the FastAPI server so the
// browser only ever talks to the same origin it loaded the page from,
// avoiding CORS / mixed-content / wrong-localhost failures.
const API_PATHS = [
  "/auth",
  "/debates",
  "/scripts",
  "/competitions",
  "/schedule",
  "/practice",
  "/documents",
  "/writing",
  "/bug-reports",
];

export default defineConfig(({ mode }) => {
  // Read NGROK_HOST from frontend/.env (gitignored). Set it to the host that
  // ngrok assigns when you tunnel port 5173 to share the dev server publicly.
  // Leave it unset for plain localhost development.
  const env = loadEnv(mode, process.cwd(), "");
  const ngrokHost = (env.NGROK_HOST || "").trim();

  return {
    plugins: [react()],
    server: {
      host: "0.0.0.0",
      port: 5173,
      ...(ngrokHost
        ? {
            allowedHosts: [ngrokHost],
            hmr: {
              protocol: "wss",
              host: ngrokHost,
              clientPort: 443,
            },
          }
        : {}),
      proxy: Object.fromEntries(
        API_PATHS.map((p) => [
          p,
          { target: BACKEND, changeOrigin: true, ws: true },
        ]),
      ),
    },
  };
});
