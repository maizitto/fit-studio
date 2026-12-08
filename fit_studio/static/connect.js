"use strict";

// "Connect an assistant": the exact configuration for each MCP client, built from this computer's
// command (stdio) or the local HTTP address. Uses helpers from app.js.

const connectState = { info: null, client: localStorage.getItem("fit-studio-client") || "claude-desktop" };

const quoteArg = (text) => (/^[\w@%+=:,./-]+$/.test(text) ? text : `"${text.replace(/(["\\$`])/g, "\\$1")}"`);
const json = (value) => JSON.stringify(value, null, 2);
const tomlString = (text) => JSON.stringify(text);

// Each client: where the text goes and the text itself. stdio = { command, args }.
const CLIENTS = [
  { id: "claude-desktop", name: "Claude Desktop", where: "Settings → Developer → Edit Config (claude_desktop_config.json), then restart Claude.",
    text: (s) => json({ mcpServers: { "fit-studio": { command: s.command, args: s.args } } }) },
  { id: "claude-code", name: "Claude Code", where: "Run in a terminal:",
    text: (s) => `claude mcp add fit-studio -- ${[s.command, ...s.args].map(quoteArg).join(" ")}` },
  { id: "codex", name: "Codex CLI", where: "Add to ~/.codex/config.toml:",
    text: (s) => `[mcp_servers.fit-studio]\ncommand = ${tomlString(s.command)}\nargs = [${s.args.map(tomlString).join(", ")}]` },
  { id: "opencode", name: "OpenCode", where: "Add to opencode.json (project) or ~/.config/opencode/opencode.json. Works with any model OpenCode reaches, OpenRouter included.",
    text: (s) => json({ $schema: "https://opencode.ai/config.json", mcp: { "fit-studio": { type: "local", command: [s.command, ...s.args], enabled: true } } }) },
  { id: "gemini", name: "Gemini CLI", where: "Add to ~/.gemini/settings.json:",
    text: (s) => json({ mcpServers: { "fit-studio": { command: s.command, args: s.args } } }) },
  { id: "cursor", name: "Cursor", where: "Add to ~/.cursor/mcp.json:",
    text: (s) => json({ mcpServers: { "fit-studio": { command: s.command, args: s.args } } }) },
  { id: "vscode", name: "VS Code", where: "Add to .vscode/mcp.json, or run “MCP: Add Server” from the command palette:",
    text: (s) => json({ servers: { "fit-studio": { type: "stdio", command: s.command, args: s.args } } }) },
  { id: "lmstudio", name: "LM Studio", where: "Program → Install → Edit mcp.json. Use a model that supports tool calls.",
    text: (s) => json({ mcpServers: { "fit-studio": { command: s.command, args: s.args } } }) },
  { id: "other", name: "Other (Cline, Windsurf, Goose…)", where: "Most clients that start a local MCP server take a command and its arguments in this form:",
    text: (s) => json({ mcpServers: { "fit-studio": { command: s.command, args: s.args } } }) },
  { id: "http", name: "By URL (Open WebUI, others)", http: true },
  { id: "chatgpt", name: "ChatGPT", http: true },
];

async function loadConnect() {
  try {
    connectState.info = await (await api("/api/connect")).json();
    renderConnect();
  } catch (error) { $("#connect-body").innerHTML = `<p class="option-note">${escape(error.message)}</p>`; }
}
window.loadConnect = loadConnect;

function codeBlock(text, label) {
  return `<div class="code-copy"><pre class="mcp-config" tabindex="0" aria-label="${escape(t(label))}">${escape(text)}</pre><button class="button button-outline" data-copy-code>${escape(t("Copy"))}</button></div>`;
}

function httpPanel(http) {
  const state = http.running
    ? `<p class="inbox-status"><span class="note-dot live"></span>${escape(t("Serving MCP at {url}", { url: http.url }))}${http.read_only ? ` · ${escape(t("read only"))}` : ""}</p>`
    : `<p class="inbox-status"><span class="note-dot"></span>${escape(t(http.error || "The HTTP server is off."))}</p>`;
  return `${state}
    <div class="proposal-actions">
      <button class="button ${http.running ? "button-outline" : "button-dark"}" data-http-toggle>${escape(t(http.running ? "Stop" : "Start the HTTP server"))}</button>
      <label class="check-filter"><input type="checkbox" id="http-read-only" ${http.read_only ? "checked" : ""}>${escape(t("Read only (no suggestions)"))}</label>
      <button class="text-button" data-rotate-token>${escape(t("New token"))}</button>
    </div>
    <p class="option-note">${escape(t("Port {port} on this computer only. Every request needs the token; a new token locks out every client that has the old one. Starts again with FIT Studio while turned on.", { port: http.port }))}</p>`;
}

function renderConnect() {
  const info = connectState.info;
  const client = CLIENTS.find((c) => c.id === connectState.client) || CLIENTS[0];
  const picker = `<label class="connect-pick">${escape(t("Your assistant"))}<select id="connect-client">${CLIENTS.map((c) => `<option value="${c.id}" ${c.id === client.id ? "selected" : ""}>${escape(t(c.name))}</option>`).join("")}</select></label>`;
  let body = "";
  if (!client.http) {
    body = `<p class="option-note">${escape(t(client.where))}</p>${codeBlock(client.text(info.stdio), "MCP client configuration")}
      <p class="option-note">${escape(t("The client starts FIT Studio's MCP server itself when it needs it: the dashboard does not have to be open."))}</p>`;
  } else if (client.id === "http") {
    const http = info.http;
    body = `<p class="option-note">${escape(t("For clients that take a URL instead of a command. Give them the address and the token as a Bearer header, or the address with the token inside if they take only a URL."))}</p>
      ${httpPanel(http)}
      ${codeBlock(`URL: ${http.url}\nAuthorization: Bearer ${http.token}`, "Address and header")}
      ${codeBlock(http.url_with_token, "Address with the token")}
      <p class="option-note">${escape(t("Open WebUI in Docker: use host.docker.internal instead of 127.0.0.1 (Admin settings → External tools → MCP, Streamable HTTP, Bearer key)."))}</p>`;
  } else {
    const http = info.http;
    body = `<p>${escape(t("Simplest, every plan: copy the context pack (Export page) and paste it into a chat. ChatGPT reads it; it cannot propose changes here, and you copy any change into the plan yourself."))}</p>
      <details class="connect-advanced"><summary>${escape(t("Advanced: connect ChatGPT directly"))}</summary>
      <p class="option-note">${escape(t("ChatGPT connects only to servers on the internet (HTTPS), on paid plans, as a custom connector or app; the menu has changed name more than once. FIT Studio stays on this computer, so you need a tunnel that you start and stop yourself:"))}</p>
      <ol class="connect-steps">
        <li>${escape(t("Start the HTTP server here (read only is a good idea)."))}</li>
        <li>${escape(t("Run a tunnel to it, for example:"))}${codeBlock(`cloudflared tunnel --url http://127.0.0.1:${http.port}`, "Tunnel command")}</li>
        <li>${escape(t("In ChatGPT add a custom MCP connector with the tunnel's https address followed by the token path, and no authentication:"))}${codeBlock(`https://<tunnel-address>/${http.token}/mcp`, "Connector address")}</li>
        <li>${escape(t("When you are done, stop the tunnel and press New token."))}</li>
      </ol>
      <div class="quality-note">${icon("alert")}<span>${escape(t("While the tunnel runs, anyone with this address can read your training summaries, and they pass through the tunnel provider and OpenAI. GPS and identifiers are never included."))}</span></div>
      ${httpPanel(http)}</details>`;
  }
  $("#connect-body").innerHTML = picker + body;
}

$("#connect-body").addEventListener("change", async (event) => {
  if (event.target.id === "connect-client") {
    connectState.client = event.target.value;
    localStorage.setItem("fit-studio-client", connectState.client);
    renderConnect();
  } else if (event.target.id === "http-read-only" && connectState.info.http.running) {
    await setHttp(true, event.target.checked);
  }
});

async function setHttp(enabled, readOnly) {
  try {
    const response = await api("/api/connect/http", jsonOptions({ enabled, read_only: readOnly }, "PUT"));
    connectState.info = await response.json();
    renderConnect();
    toast(enabled ? "HTTP server running." : "HTTP server stopped.");
  } catch (error) { toast(error.message, true); }
}

$("#connect-body").addEventListener("click", async (event) => {
  const copy = event.target.closest("[data-copy-code]");
  if (copy) {
    try { await navigator.clipboard.writeText(copy.previousElementSibling.textContent); toast("Copied."); }
    catch (_) { toast("Select the text and copy it manually.", true); }
    return;
  }
  if (event.target.closest("[data-http-toggle]")) {
    const http = connectState.info.http;
    await setHttp(!http.running, $("#http-read-only")?.checked ?? http.read_only);
    return;
  }
  if (event.target.closest("[data-rotate-token]") && confirm(t("Make a new token? Clients using the old one stop working until you give them the new address."))) {
    try {
      connectState.info = await (await api("/api/connect/token", { method: "POST" })).json();
      renderConnect();
      toast("New token made.");
    } catch (error) { toast(error.message, true); }
  }
});

loadConnect();
