// No credentials or dependencies: validate signed manifests and actual range reads.
import { readFileSync } from 'node:fs';
import { createPublicKey, verify } from 'node:crypto';

const rawKey = Buffer.from(readFileSync(process.argv[2] || new URL('./public-update-key.txt', import.meta.url), 'utf8').trim(), 'base64url');
if (rawKey.length !== 32) throw Error('Invalid public update key');
const key = createPublicKey({ key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), rawKey]), type: 'spki', format: 'der' });
const canonical = value => JSON.stringify(value && typeof value === 'object' && !Array.isArray(value)
  ? Object.fromEntries(Object.keys(value).sort().map(k => [k, value[k]])) : value);
const primary = 'https://trial.groupinterview.online/updates/';
const fallback = 'https://raw.githubusercontent.com/llingqi77-tech/yuejuan/main/update/';
const snapshots = [];
async function request(url, options = {}) {
  if (!url.startsWith('https://')) throw Error('HTTPS required');
  const response = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(20000), ...options });
  if (!response.ok) throw Error(`${response.status}: ${url}`);
  return response;
}
for (const channel of ['formal', 'free', 'stable']) {
  const name = channel === 'stable' ? 'manifest.json' : `${channel}.json`;
  const values = [];
  for (const origin of [primary, fallback]) {
    const envelope = await (await request(origin + name)).json();
    const p = envelope.payload;
    if (!verify(null, Buffer.from(canonical(p), 'utf8'), key, Buffer.from(envelope.signature, 'base64url'))) throw Error('Manifest signature mismatch');
    if (p.product !== 'ai-grading-master' || p.schema !== 1 || p.channel !== channel || !/^\d+\.\d+\.\d+$/.test(p.version) || !/^[a-f0-9]{64}$/.test(p.sha256)) throw Error('Manifest shape mismatch');
    if (!p.download_url.startsWith(primary) || !(p.size > 0 && p.size <= 512 * 1024 * 1024)) throw Error('Public origin or size mismatch');
    values.push(p);
  }
  if (canonical(values[0]) !== canonical(values[1])) throw Error(`Channel drift: ${channel}`);
  snapshots.push({ channel, version: values[0].version, sha256: values[0].sha256 });
  if (channel !== 'stable') {
    const p = values[0];
    const head = await request(p.download_url, { method: 'HEAD' });
    if (head.headers.get('content-length') !== String(p.size)) throw Error('HEAD size mismatch');
    const range = await request(p.download_url, { headers: { Range: 'bytes=0-65535' } });
    const bytes = Buffer.from(await range.arrayBuffer());
    if (range.status !== 206 || range.headers.get('content-range') !== `bytes 0-65535/${p.size}` || bytes.length !== 65536 || bytes.subarray(0, 2).toString() !== 'MZ') throw Error('Range download mismatch');
  }
}
if (new Set(snapshots.map(v => v.version)).size !== 1) throw Error('Edition version drift');
console.log(JSON.stringify({ pass: true, channels: snapshots }, null, 2));
