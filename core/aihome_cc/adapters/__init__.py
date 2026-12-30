"""Адаптери — тонкі обгортки над фасадом, що виставляють ядро назовні.

  http_api   -> HTTP (майбутній GUI); у M1 — /health /status /telemetry (stdlib)
  mqtt_adapter -> Home Assistant (Discovery + heartbeat + базове керування)
  mcp_server -> агент-рантайми (OpenClaw/Hermes/Claude Code) — скелет наступної фази
"""
