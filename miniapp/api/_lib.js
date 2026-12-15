// Общие функции API мини-приложения.
// Данные хранятся в Google Apps Script (APPS_SCRIPT_URL / APPS_SCRIPT_SECRET) — их пишет бот на сервере.
// Пользователь проверяется по подписи Telegram (Ed25519, «Validating data for Third-Party Use»):
// токен бота здесь не нужен — только публичный ID бота и список разрешённых пользователей из снимка.
import crypto from 'node:crypto';

const TG_PUBLIC_KEY_HEX = 'e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d';
const SPKI_PREFIX = Buffer.from('302a300506032b6570032100', 'hex');
const MAX_AGE_SEC = 24 * 3600;

export async function store(kind, extra = {}) {
  const r = await fetch(process.env.APPS_SCRIPT_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain' },
    body: JSON.stringify({ secret: process.env.APPS_SCRIPT_SECRET, kind, ...extra }),
    redirect: 'follow',
  });
  const text = await r.text();
  try { return JSON.parse(text); } catch { throw new Error('store: ' + text.slice(0, 120)); }
}

export function verifyInitData(initData, botId, allowedIds) {
  if (!initData) throw new Error('no_init_data');
  const params = new URLSearchParams(initData);
  const signature = params.get('signature');
  if (!signature) throw new Error('no_signature');
  const pairs = [];
  for (const [k, v] of params) if (k !== 'hash' && k !== 'signature') pairs.push(`${k}=${v}`);
  pairs.sort();
  const dataCheck = `${botId}:WebAppData\n${pairs.join('\n')}`;
  const key = crypto.createPublicKey({
    key: Buffer.concat([SPKI_PREFIX, Buffer.from(TG_PUBLIC_KEY_HEX, 'hex')]), format: 'der', type: 'spki',
  });
  const ok = crypto.verify(null, Buffer.from(dataCheck), key, Buffer.from(signature, 'base64url'));
  if (!ok) throw new Error('bad_signature');
  const age = Date.now() / 1000 - Number(params.get('auth_date') || 0);
  if (age > MAX_AGE_SEC) throw new Error('expired');
  const user = JSON.parse(params.get('user') || '{}');
  if (!allowedIds.map(String).includes(String(user.id))) throw new Error('forbidden_user');
  return user;
}

export async function authed(req) {
  const res = await store('get_snapshot');
  if (!res.ok) { const e = new Error('no_data'); e.status = 503; throw e; }
  const snap = res.snapshot;
  try {
    verifyInitData(req.headers['x-init-data'], snap.config.bot_id, snap.config.allowed_ids);
  } catch (err) { err.status = 403; throw err; }
  return snap;
}

export function fail(res, err) {
  res.status(err.status || 500).json({ ok: false, error: String(err.message || err) });
}
