import { authed, store, fail } from './_lib.js';

const TYPES = new Set(['send_review', 'skip_review', 'regenerate_review', 'send_chat', 'skip_chat', 'regenerate_chat', 'refresh', 'doc']);

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false });
  try {
    await authed(req);
    const body = typeof req.body === 'string' ? JSON.parse(req.body || '{}') : (req.body || {});
    if (!TYPES.has(body.type)) return res.status(400).json({ ok: false, error: 'bad_type' });
    const action = { type: body.type, review_id: body.review_id ?? null, chat_id: body.chat_id ?? null,
                     text: typeof body.text === 'string' ? body.text.slice(0, 1000) : null, at: Date.now() };
    if (body.type === 'doc') {
      if (!['olabel', 'sku', 'act', 'ilabels', 'accept', 'pack'].includes(body.kind) || !/^\d{1,15}$/.test(String(body.ref))) {
        return res.status(400).json({ ok: false, error: 'bad_doc' });
      }
      action.kind = body.kind; action.ref = Number(body.ref);
    }
    const r = await store('add_action', { action });
    res.status(200).json({ ok: !!r.ok });
  } catch (err) { fail(res, err); }
}
