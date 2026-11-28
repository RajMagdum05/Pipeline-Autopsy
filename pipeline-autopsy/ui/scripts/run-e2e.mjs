import { spawn } from 'node:child_process'
import net from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const scriptDir = path.dirname(fileURLToPath(import.meta.url))
const uiDir = path.resolve(scriptDir, '..')
const server = net.createServer()

await new Promise((resolve, reject) => {
  server.once('error', reject)
  server.listen(0, '127.0.0.1', resolve)
})
const address = server.address()
const port = typeof address === 'object' && address ? address.port : 0
await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
if (!port) throw new Error('Could not reserve a local port for the Autopsy browser test')

const cli = path.join(uiDir, 'node_modules', '@playwright', 'test', 'cli.js')
const child = spawn(process.execPath, [cli, 'test'], {
  cwd: uiDir,
  env: { ...process.env, AUTOPSY_E2E_PORT: String(port) },
  stdio: 'inherit',
})

child.on('error', (error) => {
  console.error(error)
  process.exitCode = 1
})
child.on('exit', (code, signal) => {
  process.exitCode = code ?? (signal ? 1 : 0)
})
