import { homedir } from "node:os"
import { join } from "node:path"
import { pathToFileURL } from "node:url"

// Трассы opencode в локальный Langfuse (http://localhost:3000). Вся логика в
// ~/langfuse/agents/opencode-langfuse.mjs: ключи из ~/langfuse/.env, адрес только localhost.
// Langfuse не запущен при старте opencode: трассировка выключена, opencode работает как обычно.

const LOADER = pathToFileURL(join(homedir(), "langfuse", "agents", "opencode-langfuse.mjs")).href

let pluginPromise
function loadPlugin() {
  pluginPromise ??= import(LOADER)
    .then((m) => m.loadLangfusePlugin())
    .catch((error) => {
      console.warn(`[langfuse-local] ${error.message}`)
      return null
    })
  return pluginPromise
}

// Объект, а не функция: загрузчик opencode 2.x проверяет default на typeof === "object" (как в rtk.ts).
const LangfuseLocalPlugin = {
  id: "langfuse-local",

  async setup(ctx) {
    const plugin = await loadPlugin()
    return plugin?.setup ? plugin.setup(ctx) : undefined
  },

  async server(...args) {
    const plugin = await loadPlugin()
    return plugin?.server ? plugin.server(...args) : {}
  },
}

export default LangfuseLocalPlugin
export { LangfuseLocalPlugin }
