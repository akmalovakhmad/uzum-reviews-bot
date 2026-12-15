import { authed, fail } from './_lib.js';

export default async function handler(req, res) {
  try {
    const snap = await authed(req);
    delete snap.config;
    res.setHeader('Cache-Control', 'no-store');
    res.status(200).json({ ok: true, data: snap });
  } catch (err) { fail(res, err); }
}
