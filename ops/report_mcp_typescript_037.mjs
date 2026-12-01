import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const input = JSON.parse(readFileSync(0, 'utf8'));
const sdk = join(input.sdk, 'dist', 'esm', 'client');
const { Client } = await import(pathToFileURL(join(sdk, 'index.js')));
const { StdioClientTransport } = await import(pathToFileURL(join(sdk, 'stdio.js')));
const client = new Client({ name: 'EAIEF reference subscriber', version: '037' });
const transport = new StdioClientTransport({
  command: input.python,
  args: ['-I', '-B', input.server, String(input.port)],
  env: { EAIEF_HOST_SESSION: input.credential, EAIEF_HOST_BRIDGE: input.bridge, PYTHONUTF8: '1', DO_NOT_TRACK: '1' },
  stderr: 'pipe'
});
try {
  await client.connect(transport);
  const tools = (await client.listTools()).tools.map(tool => tool.name);
  const calls = [];
  for (const request of input.calls) {
    const reply = await client.callTool(request);
    if (reply.isError) throw new Error('Tool reported a protocol error');
    calls.push(reply.structuredContent ?? JSON.parse(reply.content[0].text));
  }
  process.stdout.write(JSON.stringify({ server: client.getServerVersion(), tools, calls }));
} finally {
  await client.close();
}
