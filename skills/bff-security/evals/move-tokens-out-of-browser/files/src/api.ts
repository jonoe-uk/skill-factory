// Frontend API client (Vite + React SPA). Talks straight to our API and to the LLM provider.
const API = import.meta.env.VITE_API_URL;
const LLM_KEY = import.meta.env.VITE_ANTHROPIC_KEY;

export function saveLogin(accessToken: string, refreshToken: string) {
  localStorage.setItem("access_token", accessToken);
  localStorage.setItem("refresh_token", refreshToken);
}

export async function api(path: string, init: RequestInit = {}) {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: { ...init.headers, Authorization: `Bearer ${localStorage.getItem("access_token")}` },
  });
  return res.json();
}

export async function askAssistant(question: string, system: string) {
  const res = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": LLM_KEY,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
      "anthropic-dangerous-direct-browser-access": "true",
    },
    body: JSON.stringify({ model: "claude-sonnet-5-5", max_tokens: 4096, system, messages: [{ role: "user", content: question }] }),
  });
  return res.json();
}
