"""Адаптери — тонкі обгортки над фасадом, що виставляють ядро назовні.

  http_api   -> HTTP: API застосунку (v1) і маршрути читання для агентів (/status /telemetry …, з токеном)
  mqtt_adapter -> Home Assistant (Discovery + heartbeat + базове керування)
  mcp_server -> агент-рантайми (OpenClaw/Hermes/Claude Code) — скелет наступної фази
"""
