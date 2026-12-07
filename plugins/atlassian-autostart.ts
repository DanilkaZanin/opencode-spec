import { execFile } from "node:child_process"
import { homedir } from "node:os"
import { join } from "node:path"

// Перед подключением MCP поднимает Docker-контейнер mcp-atlassian (Jira/Confluence), если он не отвечает:
// при необходимости запускает Docker Desktop. Вся логика в scripts/ensure-atlassian.ps1,
// плагин только вызывает его и ждёт. Ошибка не мешает старту opencode: пишется в консоль.

const SCRIPT = join(homedir(), ".config", "opencode", "scripts", "ensure-atlassian.ps1")
const TIMEOUT_MS = 200_000

function ensureAtlassian(): Promise<void> {
  return new Promise((resolve) => {
    execFile(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", SCRIPT],
      { timeout: TIMEOUT_MS, windowsHide: true },
      (error, stdout) => {
        if (error) console.warn(`[atlassian-autostart] ${String(stdout).trim() || error.message}`)
        resolve()
      },
    )
  })
}

// Объект, а не функция: загрузчик opencode 2.x проверяет default на typeof === "object" (как в rtk.ts).
const AtlassianAutostartPlugin = {
  id: "atlassian-autostart",

  async setup() {
    await ensureAtlassian()
  },

  async server() {
    await ensureAtlassian()
    return {}
  },
}

export default AtlassianAutostartPlugin
export { AtlassianAutostartPlugin }
